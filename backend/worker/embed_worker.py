"""Embedding worker: a job queue consumer built on PostgreSQL.

Run it as a separate process. Any number can run at once, because jobs are claimed with
FOR UPDATE SKIP LOCKED, which gives each row to exactly one worker.

    python -m worker.embed_worker
"""

import logging
import signal
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

import numpy as np
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import get_session_factory
from app.models import Photo, PhotoEmbedding
from app.services.embedder import Embedder, create_embedder, prepare_image
from app.services.maintenance import run_nightly_maintenance
from app.services.storage import media_path

BATCH_SIZE = 16
MAX_ATTEMPTS = 3
POLL_SECONDS = 2.0
STUCK_AFTER_SECONDS = 600
RECLAIM_EVERY_SECONDS = 60.0
MAINTENANCE_EVERY_SECONDS = 24 * 60 * 60.0
MAX_ERROR_LENGTH = 2000

logger = logging.getLogger("embed_worker")

# The model filter means a worker only takes jobs for the model it has loaded.
CLAIM_JOBS = text(
    """
    UPDATE embedding_job
    SET status = 'running', locked_at = now(), attempts = attempts + 1
    WHERE job_id IN (
        SELECT job_id FROM embedding_job
        WHERE status = 'pending' AND model_id = :model_id
        ORDER BY created_at
        LIMIT :batch_size
        FOR UPDATE SKIP LOCKED
    )
    RETURNING job_id, photo_id, model_id
    """
)
_MARK_DONE = text(
    """
    UPDATE embedding_job
    SET status = 'done', finished_at = now(), last_error = NULL
    WHERE job_id = :job_id
    """
)
_RETRY_OR_FAIL = """
    status = CASE WHEN attempts < :max_attempts
                  THEN 'pending'::job_status ELSE 'failed'::job_status END,
    last_error = :error,
    locked_at = NULL,
    finished_at = CASE WHEN attempts < :max_attempts THEN NULL ELSE now() END
"""
_RECORD_FAILURE = text(f"UPDATE embedding_job SET {_RETRY_OR_FAIL} WHERE job_id = :job_id")
# A job that keeps killing workers must not be retried forever, so the attempt limit applies.
_RECLAIM_STUCK = text(
    f"""
    UPDATE embedding_job SET {_RETRY_OR_FAIL}
    WHERE status = 'running' AND locked_at < now() - make_interval(secs => :stuck_after)
    """
)


@dataclass(frozen=True)
class Job:
    """A claimed row of embedding_job."""

    job_id: int
    photo_id: uuid.UUID
    model_id: int


class EmbedWorker:
    """Claims embedding jobs, embeds their photos and records the results."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        embedder: Embedder,
        media_root: Path,
        model_id: int,
    ) -> None:
        self._sessions = session_factory
        self._embedder = embedder
        self._media_root = media_root
        self._model_id = model_id
        self._next_maintenance = 0.0

    def claim_jobs(self) -> list[Job]:
        """Atomically mark up to one batch of pending jobs as running and return them."""
        with self._sessions() as session:
            rows = session.execute(
                CLAIM_JOBS, {"model_id": self._model_id, "batch_size": BATCH_SIZE}
            ).all()
            session.commit()
        return [Job(row.job_id, row.photo_id, row.model_id) for row in rows]

    def reclaim_stuck_jobs(self) -> int:
        """Release jobs left running by a worker that died. Returns how many."""
        with self._sessions() as session:
            result = session.execute(
                _RECLAIM_STUCK,
                {
                    "max_attempts": MAX_ATTEMPTS,
                    "error": "A worker stopped before finishing this job",
                    "stuck_after": STUCK_AFTER_SECONDS,
                },
            )
            session.commit()
        return result.rowcount

    def _record_failure(self, job: Job, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"[:MAX_ERROR_LENGTH]
        logger.warning("Job %d failed: %s", job.job_id, message)
        with self._sessions() as session:
            session.execute(
                _RECORD_FAILURE,
                {"job_id": job.job_id, "error": message, "max_attempts": MAX_ATTEMPTS},
            )
            session.commit()

    def _photo_urls(self, jobs: list[Job]) -> dict[uuid.UUID, str]:
        with self._sessions() as session:
            rows = session.execute(
                select(Photo.photo_id, Photo.storage_url).where(
                    Photo.photo_id.in_([job.photo_id for job in jobs])
                )
            )
            return {row.photo_id: row.storage_url for row in rows}

    def _load_images(self, jobs: list[Job]) -> list[tuple[Job, Image.Image]]:
        """Open each job's image. A bad file fails only its own job."""
        urls = self._photo_urls(jobs)
        loaded: list[tuple[Job, Image.Image]] = []
        for job in jobs:
            try:
                loaded.append((job, prepare_image(media_path(self._media_root, urls[job.photo_id]))))
            except Exception as exc:
                self._record_failure(job, exc)
        return loaded

    def _save_embedding(self, job: Job, vector: np.ndarray) -> None:
        """Store a vector and finish its job in one transaction.

        The upsert matters when a reclaimed job was also finished by its original worker.
        is_gallery is left out because the trigger on photo_embedding fills it in.
        """
        statement = insert(PhotoEmbedding).values(
            photo_id=job.photo_id, model_id=job.model_id, embedding=vector
        )
        statement = statement.on_conflict_do_update(
            index_elements=["photo_id", "model_id"],
            set_={"embedding": statement.excluded.embedding},
        )
        with self._sessions() as session:
            session.execute(statement)
            session.execute(_MARK_DONE, {"job_id": job.job_id})
            session.commit()

    def _embed_and_save(self, loaded: list[tuple[Job, Image.Image]]) -> int:
        try:
            vectors = self._embedder.embed([image for _, image in loaded])
        except Exception as exc:
            for job, _ in loaded:
                self._record_failure(job, exc)
            return 0

        saved = 0
        for (job, _), vector in zip(loaded, vectors, strict=True):
            try:
                self._save_embedding(job, vector)
                saved += 1
            except OperationalError:
                raise  # The database is down, so recording a failure would fail too.
            except Exception as exc:
                self._record_failure(job, exc)
        return saved

    def run_once(self) -> int:
        """Process one batch. Returns the number of jobs claimed, 0 if the queue is empty."""
        jobs = self.claim_jobs()
        if not jobs:
            return 0
        started = time.perf_counter()
        loaded = self._load_images(jobs)
        saved = self._embed_and_save(loaded) if loaded else 0
        elapsed = time.perf_counter() - started
        logger.info(
            "Embedded %d/%d photos in %.2fs (%.1f photos/s)",
            saved,
            len(jobs),
            elapsed,
            saved / elapsed if elapsed else 0.0,
        )
        return len(jobs)

    def run_maintenance_if_due(self, now: float) -> None:
        """Run the daily upkeep, once at startup and then every 24 hours."""
        if now < self._next_maintenance:
            return
        try:
            with self._sessions() as session:
                run_nightly_maintenance(session)
            logger.info("Maintenance finished")
        except OperationalError:
            raise  # The database is down, so the next loop should try again.
        except Exception:
            logger.exception("Maintenance failed")
        self._next_maintenance = now + MAINTENANCE_EVERY_SECONDS

    def _tick(self, next_reclaim: float) -> tuple[int, float]:
        now = time.monotonic()
        if now >= next_reclaim:
            reclaimed = self.reclaim_stuck_jobs()
            if reclaimed:
                logger.warning("Released %d stuck jobs", reclaimed)
            next_reclaim = now + RECLAIM_EVERY_SECONDS
        self.run_maintenance_if_due(now)
        return self.run_once(), next_reclaim

    def run(self, stop: threading.Event) -> None:
        """Process jobs until stop is set. The batch in progress is always finished."""
        next_reclaim = 0.0
        while not stop.is_set():
            try:
                claimed, next_reclaim = self._tick(next_reclaim)
            except OperationalError as exc:
                logger.warning("Database unavailable, will retry: %s", exc.orig)
                claimed = 0
            if claimed == 0:
                stop.wait(POLL_SECONDS)


def main() -> None:
    """Load the model once, then consume the queue until interrupted."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    stop = threading.Event()

    def request_stop(signum: int, _: FrameType | None) -> None:
        logger.info("Received signal %s, finishing the current batch", signum)
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    settings = get_settings()
    logger.info("Loading %s (%s)", settings.model_name, settings.model_pretrained)
    embedder = create_embedder(settings)
    logger.info("Model loaded, waiting for jobs for model_id=%d", settings.model_id)

    EmbedWorker(get_session_factory(), embedder, settings.media_root, settings.model_id).run(stop)
    logger.info("Worker stopped")


if __name__ == "__main__":
    main()
