"""Read found cats and the lookup lists. Cats are added by scripts, not through the API."""

import uuid

from fastapi import APIRouter
from sqlalchemy import select, text

from app.db import DbSession
from app.errors import AppError, error_responses
from app.models import (
    Cat,
    CatSex,
    CatStatus,
    CatStatusHistory,
    CoatPattern,
    Photo,
    Shelter,
)
from app.schemas import CatDetail, CatPhoto, CatStatusChange, EnumsResponse

router = APIRouter(tags=["cats"])

_CAT_CARD = text("SELECT * FROM v_cat_card WHERE cat_id = :cat_id")


def _get_cat(db: DbSession, cat_id: uuid.UUID) -> Cat:
    cat = db.get(Cat, cat_id)
    if cat is None:
        raise AppError(404, "cat_not_found", "Cat not found")
    return cat


def _build_detail(db: DbSession, cat: Cat) -> CatDetail:
    card = db.execute(_CAT_CARD, {"cat_id": cat.cat_id}).mappings().one()
    photos = db.scalars(
        select(Photo).where(Photo.cat_id == cat.cat_id).order_by(Photo.uploaded_at)
    )
    history = db.scalars(
        select(CatStatusHistory)
        .where(CatStatusHistory.cat_id == cat.cat_id)
        .order_by(CatStatusHistory.history_id)
    )
    return CatDetail(
        **card,
        shelter_id=cat.shelter_id,
        shelter_email=db.scalar(select(Shelter.email).where(Shelter.shelter_id == cat.shelter_id)),
        est_age_months=cat.est_age_months,
        ear_tipped=cat.ear_tipped,
        description=cat.description,
        found_lat=cat.found_lat,
        found_lon=cat.found_lon,
        created_at=cat.created_at,
        updated_at=cat.updated_at,
        photos=[CatPhoto.model_validate(photo) for photo in photos],
        status_history=[CatStatusChange.model_validate(change) for change in history],
    )


@router.get("/enums", response_model=EnumsResponse)
def list_enums() -> EnumsResponse:
    """Return the allowed values for sex, coat pattern and cat status."""
    return EnumsResponse(sexes=list(CatSex), patterns=list(CoatPattern), statuses=list(CatStatus))


@router.get("/cats/{cat_id}", response_model=CatDetail, responses=error_responses(404, 422))
def get_cat(cat_id: uuid.UUID, db: DbSession) -> CatDetail:
    """Return a cat with its photos and status history."""
    return _build_detail(db, _get_cat(db, cat_id))
