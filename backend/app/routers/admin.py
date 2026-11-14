"""Operational information about the embedding pipeline."""

from fastapi import APIRouter
from sqlalchemy import text

from app.db import DbSession
from app.schemas import EmbeddingProgressRow

router = APIRouter(prefix="/admin", tags=["admin"])

_PROGRESS = text("SELECT model, status, jobs FROM v_embedding_progress ORDER BY model, status")


@router.get("/embedding-progress", response_model=list[EmbeddingProgressRow])
def embedding_progress(db: DbSession) -> list[EmbeddingProgressRow]:
    """Return job counts per model and status."""
    return [EmbeddingProgressRow(**row) for row in db.execute(_PROGRESS).mappings()]
