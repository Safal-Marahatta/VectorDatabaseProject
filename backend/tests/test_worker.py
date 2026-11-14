"""The PostgreSQL job queue, run against the real database with a stand-in model."""

import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.models import Shelter
from app.services.maintenance import run_nightly_maintenance
from worker.embed_worker import CLAIM_JOBS, EmbedWorker

Sessions = sessionmaker[Session]
DIM = 512


class FakeEmbedder:
    """Returns unit vectors and remembers which images it was given."""

    dim = DIM

    def __init__(self, delay: float = 0.0, output_dim: int = DIM) -> None:
        self._delay = delay
        self._output_dim = output_dim
        self._lock = threading.Lock()
        self.seen: list[tuple[int, int, int]] = []

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        time.sleep(self._delay)
        with self._lock:
            self.seen.extend(image.getpixel((0, 0)) for image in images)
        vectors = np.zeros((len(images), self._output_dim), dtype=np.float32)
        vectors[:, 0] = 1.0
        return vectors


class FailingEmbedder:
    dim = DIM

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        raise RuntimeError("out of memory")


def _make_cat(sessions: Sessions, shelter: Shelter) -> uuid.UUID:
    with sessions() as session:
        cat_id = session.scalar(
            text("INSERT INTO cat (shelter_id, found_date) VALUES (:s, '2026-01-01') RETURNING cat_id"),
            {"s": shelter.shelter_id},
        )
        session.commit()
    return cat_id


def _save_png(media_root: Path, name: str, index: int) -> str:
    """Write a PNG whose first pixel identifies it, and return its URL."""
    path = media_root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (index % 256, index // 256, 7)).save(path, format="PNG")
    return f"/media/{name}"


def _insert_photo(sessions: Sessions, url: str, cat_id: uuid.UUID) -> uuid.UUID:
    with sessions() as session:
        photo_id = session.scalar(
            text(
                "INSERT INTO photo (cat_id, storage_url, sha256, mime_type) "
                "VALUES (:c, :u, md5(random()::text) || md5(random()::text), 'image/png') "
                "RETURNING photo_id"
            ),
            {"c": cat_id, "u": url},
        )
        session.commit()
    return photo_id


@pytest.fixture
def photos(
    session_factory: Sessions, make_shelter: Callable[[], Shelter], media_root: Path
) -> Callable[[int], list[uuid.UUID]]:
    """Return a function creating photos of one cat, each with a queued job."""

    def build(count: int) -> list[uuid.UUID]:
        cat_id = _make_cat(session_factory, make_shelter())
        return [
            _insert_photo(session_factory, _save_png(media_root, f"{cat_id}/{i}.png", i), cat_id)
            for i in range(count)
        ]

    return build


@pytest.fixture
def worker(session_factory: Sessions, media_root: Path) -> EmbedWorker:
    return EmbedWorker(session_factory, FakeEmbedder(), media_root, model_id=1)


def _job_rows(sessions: Sessions) -> list:
    with sessions() as session:
        return session.execute(
            text(
                "SELECT job_id, photo_id, status, attempts, last_error, locked_at, finished_at "
                "FROM embedding_job ORDER BY job_id"
            )
        ).all()


def _statuses(sessions: Sessions) -> Counter[str]:
    return Counter(row.status for row in _job_rows(sessions))


def _count_embeddings(sessions: Sessions) -> int:
    with sessions() as session:
        return session.scalar(text("SELECT count(*) FROM photo_embedding"))


def test_claim_marks_one_batch_running(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(20)
    claimed = worker.claim_jobs()
    assert len(claimed) == 16
    assert _statuses(session_factory) == {"running": 16, "pending": 4}
    running = [row for row in _job_rows(session_factory) if row.status == "running"]
    assert all(row.attempts == 1 and row.locked_at is not None for row in running)


def test_claim_takes_oldest_jobs_first(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(18)
    with session_factory() as session:
        session.execute(
            text(
                "UPDATE embedding_job SET created_at = now() - interval '1 hour' "
                "WHERE job_id IN (SELECT job_id FROM embedding_job ORDER BY job_id DESC LIMIT 2)"
            )
        )
        session.commit()
    newest_two = {row.job_id for row in _job_rows(session_factory)[-2:]}
    assert newest_two <= {job.job_id for job in worker.claim_jobs()}


def test_claim_returns_nothing_on_an_empty_queue(worker: EmbedWorker) -> None:
    assert worker.claim_jobs() == []


def test_claim_ignores_jobs_for_other_models(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photo_id = photos(1)[0]
    with session_factory() as session:
        session.execute(text("UPDATE embedding_job SET status = 'done'"))
        model_id = session.scalar(
            text(
                "INSERT INTO embedding_model (name, dims, is_active) "
                "VALUES ('other-model', 384, false) RETURNING model_id"
            )
        )
        session.execute(
            text("INSERT INTO embedding_job (photo_id, model_id) VALUES (:p, :m)"),
            {"p": photo_id, "m": model_id},
        )
        session.commit()
    try:
        assert worker.claim_jobs() == []
    finally:
        with session_factory() as session:
            session.execute(text("DELETE FROM embedding_job WHERE model_id = :m"), {"m": model_id})
            session.execute(text("DELETE FROM embedding_model WHERE model_id = :m"), {"m": model_id})
            session.commit()


def test_open_transactions_claim_different_jobs_without_blocking(
    photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    """SKIP LOCKED itself: the second claim runs while the first still holds its row locks."""
    photos(40)
    params = {"model_id": 1, "batch_size": 16}
    with session_factory() as first, session_factory() as second:
        second.execute(text("SET LOCAL lock_timeout = '5s'"))
        first_ids = {row.job_id for row in first.execute(CLAIM_JOBS, params)}
        second_ids = {row.job_id for row in second.execute(CLAIM_JOBS, params)}
        first.rollback()
        second.rollback()
    assert len(first_ids) == len(second_ids) == 16
    assert first_ids.isdisjoint(second_ids)


def test_two_workers_never_process_the_same_job(
    photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    total = 200
    photos(total)
    embedders = [FakeEmbedder(delay=0.02), FakeEmbedder(delay=0.02)]
    start_together = threading.Barrier(2)

    def drain(embedder: FakeEmbedder) -> None:
        worker = EmbedWorker(session_factory, embedder, media_root, model_id=1)
        start_together.wait()
        while worker.run_once():
            pass

    threads = [threading.Thread(target=drain, args=(embedder,)) for embedder in embedders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    processed = Counter(embedders[0].seen + embedders[1].seen)
    assert len(processed) == total
    assert set(processed.values()) == {1}, "a photo was embedded more than once"
    assert embedders[0].seen and embedders[1].seen, "both workers should have taken part"
    rows = _job_rows(session_factory)
    assert {row.status for row in rows} == {"done"}
    assert {row.attempts for row in rows} == {1}
    assert _count_embeddings(session_factory) == total


def test_run_once_stores_embeddings_and_finishes_jobs(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(3)
    assert worker.run_once() == 3
    rows = _job_rows(session_factory)
    assert {row.status for row in rows} == {"done"}
    assert all(row.finished_at is not None for row in rows)
    with session_factory() as session:
        stored = session.execute(
            text("SELECT is_gallery, vector_dims(embedding) AS dims FROM photo_embedding")
        ).all()
    assert [tuple(row) for row in stored] == [(True, DIM)] * 3


def test_reprocessing_a_finished_photo_overwrites_its_embedding(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(1)
    worker.run_once()
    with session_factory() as session:
        session.execute(text("UPDATE embedding_job SET status = 'pending'"))
        session.commit()
    worker.run_once()
    assert _count_embeddings(session_factory) == 1
    assert _statuses(session_factory) == {"done": 1}


def test_missing_file_fails_only_its_own_job(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(3)
    next(media_root.rglob("0.png")).unlink()
    worker.run_once()
    assert _statuses(session_factory) == {"done": 2, "pending": 1}
    failed = next(row for row in _job_rows(session_factory) if row.status == "pending")
    assert "FileNotFoundError" in failed.last_error
    assert failed.attempts == 1
    assert failed.locked_at is None


def test_corrupt_file_records_the_error(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(1)
    next(media_root.rglob("0.png")).write_bytes(b"garbage")
    worker.run_once()
    assert "UnidentifiedImageError" in _job_rows(session_factory)[0].last_error


def test_job_fails_for_good_after_three_attempts(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(1)
    next(media_root.rglob("0.png")).unlink()
    assert worker.run_once() == 1
    assert _statuses(session_factory) == {"pending": 1}
    assert worker.run_once() == 1
    assert _statuses(session_factory) == {"pending": 1}
    assert worker.run_once() == 1
    assert _statuses(session_factory) == {"failed": 1}
    row = _job_rows(session_factory)[0]
    assert row.attempts == 3
    assert row.finished_at is not None
    assert worker.run_once() == 0


def test_successful_retry_clears_the_error(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(1)
    path = next(media_root.rglob("0.png"))
    data = path.read_bytes()
    path.unlink()
    worker.run_once()
    path.write_bytes(data)
    worker.run_once()
    row = _job_rows(session_factory)[0]
    assert (row.status, row.attempts, row.last_error) == ("done", 2, None)


def test_model_failure_is_recorded_for_the_whole_batch(
    photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(2)
    EmbedWorker(session_factory, FailingEmbedder(), media_root, model_id=1).run_once()
    rows = _job_rows(session_factory)
    assert {row.status for row in rows} == {"pending"}
    assert all("out of memory" in row.last_error for row in rows)


def test_wrong_vector_size_is_caught_by_the_database_trigger(
    photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions, media_root: Path
) -> None:
    photos(1)
    EmbedWorker(session_factory, FakeEmbedder(output_dim=3), media_root, model_id=1).run_once()
    assert "embedding has 3 dims, model 1 expects 512" in _job_rows(session_factory)[0].last_error
    assert _count_embeddings(session_factory) == 0


def _make_stuck(sessions: Sessions, minutes: int, attempts: int = 1) -> None:
    with sessions() as session:
        session.execute(
            text(
                "UPDATE embedding_job SET status = 'running', attempts = :a, "
                "locked_at = now() - make_interval(mins => :m)"
            ),
            {"a": attempts, "m": minutes},
        )
        session.commit()


def test_stuck_jobs_are_released(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(2)
    _make_stuck(session_factory, minutes=11)
    assert worker.reclaim_stuck_jobs() == 2
    assert _statuses(session_factory) == {"pending": 2}
    assert worker.run_once() == 2
    assert _statuses(session_factory) == {"done": 2}


def test_recently_claimed_jobs_are_left_alone(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(2)
    _make_stuck(session_factory, minutes=9)
    assert worker.reclaim_stuck_jobs() == 0
    assert _statuses(session_factory) == {"running": 2}


def test_stuck_job_out_of_attempts_is_failed(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(1)
    _make_stuck(session_factory, minutes=11, attempts=3)
    worker.reclaim_stuck_jobs()
    assert _statuses(session_factory) == {"failed": 1}


def _run_in_thread(worker: EmbedWorker, stop: threading.Event) -> threading.Thread:
    thread = threading.Thread(target=worker.run, args=(stop,))
    thread.start()
    return thread


def test_run_drains_the_queue_and_stops_when_asked(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(20)
    stop = threading.Event()
    thread = _run_in_thread(worker, stop)
    deadline = time.monotonic() + 20
    while _statuses(session_factory) != {"done": 20} and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert _statuses(session_factory) == {"done": 20}


def test_run_survives_a_database_outage(
    worker: EmbedWorker, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    stop = threading.Event()

    def flaky_reclaim() -> int:
        nonlocal calls
        calls += 1
        stop.set()
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(worker, "reclaim_stuck_jobs", flaky_reclaim)
    worker.run(stop)
    assert calls == 1


def test_embedding_progress_counts_jobs(
    client: TestClient,
    worker: EmbedWorker,
    photos: Callable[[int], list[uuid.UUID]],
) -> None:
    photos(18)
    worker.run_once()
    assert client.get("/api/admin/embedding-progress").json() == [
        {"model": "clip-vit-b-32", "status": "pending", "jobs": 2},
        {"model": "clip-vit-b-32", "status": "done", "jobs": 16},
    ]


def _centroid_count(sessions: Sessions) -> int:
    with sessions() as session:
        return session.scalar(text("SELECT count(*) FROM cat_centroid_clip_b32"))


def test_nightly_maintenance_refreshes_the_centroids(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    photos(2)
    worker.run_once()
    with session_factory() as session:
        run_nightly_maintenance(session)
    assert _centroid_count(session_factory) == 1


def test_maintenance_runs_at_startup_and_then_waits_a_day(
    worker: EmbedWorker, photos: Callable[[int], list[uuid.UUID]], session_factory: Sessions
) -> None:
    worker.run_maintenance_if_due(1000.0)
    assert _centroid_count(session_factory) == 0
    photos(1)
    worker.run_once()

    worker.run_maintenance_if_due(1000.0 + 60)
    assert _centroid_count(session_factory) == 0

    worker.run_maintenance_if_due(1000.0 + 24 * 60 * 60)
    assert _centroid_count(session_factory) == 1
