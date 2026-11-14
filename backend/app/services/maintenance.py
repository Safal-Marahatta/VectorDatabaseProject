"""Periodic database upkeep, run by the worker."""

from sqlalchemy import text
from sqlalchemy.orm import Session

_REFRESH_CENTROIDS = text("REFRESH MATERIALIZED VIEW CONCURRENTLY cat_centroid_clip_b32")


def run_nightly_maintenance(db: Session) -> None:
    """Refresh the per-cat centroids used by the 'centroid' search strategy."""
    db.execute(_REFRESH_CENTROIDS)
    db.commit()
