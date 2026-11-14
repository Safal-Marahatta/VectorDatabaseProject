"""Read shelters and their cats."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.db import DbSession
from app.errors import AppError, error_responses
from app.models import CatStatus, Shelter
from app.schemas import CatCard, CatPage, ShelterResponse

router = APIRouter(prefix="/shelters", tags=["shelters"])

_MATCHES_SHELTER_AND_STATUS = """
    c.shelter_id = :shelter_id
    AND (CAST(:status AS cat_status) IS NULL OR c.status = CAST(:status AS cat_status))
"""
_COUNT_CATS = text(f"SELECT count(*) FROM cat c WHERE {_MATCHES_SHELTER_AND_STATUS}")
_PAGE_OF_CATS = text(
    f"""
    SELECT v.*
    FROM v_cat_card v JOIN cat c USING (cat_id)
    WHERE {_MATCHES_SHELTER_AND_STATUS}
    ORDER BY c.created_at DESC, c.cat_id
    LIMIT :limit OFFSET :offset
    """
)


def _get_shelter(db: DbSession, shelter_id: uuid.UUID) -> Shelter:
    shelter = db.get(Shelter, shelter_id)
    if shelter is None:
        raise AppError(404, "shelter_not_found", "Shelter not found")
    return shelter


@router.get("/{shelter_id}", response_model=ShelterResponse, responses=error_responses(404, 422))
def get_shelter(shelter_id: uuid.UUID, db: DbSession) -> Shelter:
    """Return one shelter."""
    return _get_shelter(db, shelter_id)


@router.get("/{shelter_id}/cats", response_model=CatPage, responses=error_responses(404, 422))
def list_shelter_cats(
    shelter_id: uuid.UUID,
    db: DbSession,
    status: CatStatus | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CatPage:
    """List a shelter's cats, newest first, optionally filtered by status."""
    _get_shelter(db, shelter_id)
    params = {"shelter_id": shelter_id, "status": status.value if status else None}
    total = db.scalar(_COUNT_CATS, params) or 0
    rows = db.execute(
        _PAGE_OF_CATS, {**params, "limit": page_size, "offset": (page - 1) * page_size}
    ).mappings()
    return CatPage(
        items=[CatCard(**row) for row in rows], total=total, page=page, page_size=page_size
    )
