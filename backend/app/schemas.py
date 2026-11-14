"""Pydantic response models. The frontend's TypeScript types are generated from these."""

import datetime as dt
import enum
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import CatSex, CatStatus, CoatPattern, JobStatus


class ErrorBody(BaseModel):
    """Machine-readable code plus a message that is safe to show to users."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """The JSON shape of every error returned by the API."""

    error: ErrorBody


class ExtensionInfo(BaseModel):
    """One PostgreSQL extension installed in the connected database."""

    name: str
    version: str


class HealthResponse(BaseModel):
    """Result of a successful health check."""

    status: Literal["ok"]
    database: Literal["connected"]
    extensions: list[ExtensionInfo]


class ShelterResponse(BaseModel):
    """A shelter."""

    model_config = ConfigDict(from_attributes=True)

    shelter_id: uuid.UUID
    name: str
    address: str
    phone: str | None
    email: str | None
    lat: float
    lon: float


class EnumsResponse(BaseModel):
    """Allowed values, so the frontend never hard-codes these lists."""

    sexes: list[CatSex]
    patterns: list[CoatPattern]
    statuses: list[CatStatus]


class CatCard(BaseModel):
    """A row of v_cat_card: the summary shown wherever a cat is listed."""

    cat_id: uuid.UUID
    intake_name: str | None
    sex: CatSex
    pattern: CoatPattern
    found_date: dt.date
    status: CatStatus
    shelter_name: str
    shelter_address: str
    shelter_phone: str | None
    cover_photo_url: str | None
    photo_count: int


class CatPhoto(BaseModel):
    """One photo of a cat."""

    model_config = ConfigDict(from_attributes=True)

    photo_id: uuid.UUID
    url: str = Field(validation_alias="storage_url")
    mime_type: str
    width_px: int | None
    height_px: int | None
    uploaded_at: dt.datetime


class CatStatusChange(BaseModel):
    """One entry of a cat's status history."""

    model_config = ConfigDict(from_attributes=True)

    old_status: CatStatus | None
    new_status: CatStatus
    changed_at: dt.datetime


class CatDetail(CatCard):
    """Everything public about one cat. The microchip number is never returned."""

    shelter_id: uuid.UUID
    shelter_email: str | None
    est_age_months: int | None
    ear_tipped: bool
    description: str | None
    found_lat: float | None
    found_lon: float | None
    created_at: dt.datetime
    updated_at: dt.datetime
    photos: list[CatPhoto]
    status_history: list[CatStatusChange]


class Aggregation(enum.StrEnum):
    """How similarities across several photos are combined into one score per cat."""

    MAX = "max"
    MEAN = "mean"
    CENTROID = "centroid"


class SearchResult(CatCard):
    """A found cat returned by a photo search."""

    similarity: float = Field(ge=0, le=1)
    best_photo_url: str
    distance_km: float | None = Field(
        ge=0, description="Null without a search location, or if the cat's location is unknown."
    )


class EmbeddingProgressRow(BaseModel):
    """A row of v_embedding_progress: how many jobs a model has in one status."""

    model: str
    status: JobStatus
    jobs: int


class CatPage(BaseModel):
    """One page of cats."""

    items: list[CatCard]
    total: int
    page: int
    page_size: int
