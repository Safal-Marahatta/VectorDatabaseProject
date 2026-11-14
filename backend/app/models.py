"""SQLAlchemy models that mirror db/schema.sql.

db/schema.sql is the single source of truth and these classes never create anything.
Constraints and indexes are declared here, with the names PostgreSQL gives them, so the
models stay a complete description of the schema. tests/test_models.py compares both.

Columns filled by the database (defaults and triggers) use server-side markers, so
SQLAlchemy leaves them out of INSERTs and reads back what the database produced.
"""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    Double,
    FetchedValue,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, ENUM, TIMESTAMP, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TimestampTz = TIMESTAMP(timezone=True)


class CatSex(enum.StrEnum):
    MALE = "male"
    FEMALE = "female"
    UNKNOWN = "unknown"


class CoatPattern(enum.StrEnum):
    SOLID = "solid"
    TABBY = "tabby"
    TORTOISESHELL = "tortoiseshell"
    CALICO = "calico"
    BICOLOR = "bicolor"
    TUXEDO = "tuxedo"
    COLORPOINT = "colorpoint"
    OTHER = "other"
    UNKNOWN = "unknown"


class CatStatus(enum.StrEnum):
    IN_SHELTER = "in_shelter"
    REUNITED = "reunited"
    ADOPTED = "adopted"
    TRANSFERRED = "transferred"
    DECEASED = "deceased"


class JobStatus(enum.StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


def _pg_enum(enum_class: type[enum.StrEnum], name: str) -> ENUM:
    """Map a Python enum onto an existing Postgres type, storing its lowercase values."""
    return ENUM(
        enum_class,
        name=name,
        create_type=False,
        values_callable=lambda members: [member.value for member in members],
    )


CatSexType = _pg_enum(CatSex, "cat_sex")
CoatPatternType = _pg_enum(CoatPattern, "coat_pattern")
CatStatusType = _pg_enum(CatStatus, "cat_status")
JobStatusType = _pg_enum(JobStatus, "job_status")


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())


def _created_at() -> Mapped[dt.datetime]:
    return mapped_column(TimestampTz, nullable=False, server_default=func.now())


def _updated_at() -> Mapped[dt.datetime]:
    return mapped_column(
        TimestampTz, nullable=False, server_default=func.now(), server_onupdate=FetchedValue()
    )


class Base(DeclarativeBase):
    """Declarative base for every table in db/schema.sql."""


class Shelter(Base):
    __tablename__ = "shelter"
    __table_args__ = (
        UniqueConstraint("name", "address", name="shelter_name_address_key"),
        CheckConstraint("lat BETWEEN -90 AND 90", name="shelter_lat_check"),
        CheckConstraint("lon BETWEEN -180 AND 180", name="shelter_lon_check"),
    )

    shelter_id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(CITEXT)
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lon: Mapped[float] = mapped_column(Double, nullable=False)
    created_at: Mapped[dt.datetime] = _created_at()


class Cat(Base):
    __tablename__ = "cat"
    __table_args__ = (
        CheckConstraint("est_age_months BETWEEN 0 AND 360", name="cat_est_age_months_check"),
        CheckConstraint("found_date <= CURRENT_DATE", name="cat_found_date_check"),
        CheckConstraint("found_lat BETWEEN -90 AND 90", name="cat_found_lat_check"),
        CheckConstraint("found_lon BETWEEN -180 AND 180", name="cat_found_lon_check"),
        CheckConstraint(
            "(found_lat IS NULL) = (found_lon IS NULL)", name="found_loc_both_or_neither"
        ),
        Index(
            "cat_microchip_uq",
            "microchip_id",
            unique=True,
            postgresql_where=text("microchip_id IS NOT NULL"),
        ),
        Index("cat_shelter_status_idx", "shelter_id", "status"),
        Index("cat_found_date_idx", "found_date"),
        Index(
            "cat_found_geo_idx",
            text("ll_to_earth(found_lat, found_lon)"),
            postgresql_using="gist",
            postgresql_where=text("found_lat IS NOT NULL"),
        ),
    )

    cat_id: Mapped[uuid.UUID] = _uuid_pk()
    shelter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shelter.shelter_id", ondelete="RESTRICT"), nullable=False
    )
    intake_name: Mapped[str | None] = mapped_column(Text)
    sex: Mapped[CatSex] = mapped_column(
        CatSexType, nullable=False, server_default=CatSex.UNKNOWN.value
    )
    pattern: Mapped[CoatPattern] = mapped_column(
        CoatPatternType, nullable=False, server_default=CoatPattern.UNKNOWN.value
    )
    est_age_months: Mapped[int | None] = mapped_column(SmallInteger)
    microchip_id: Mapped[str | None] = mapped_column(Text)
    ear_tipped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    description: Mapped[str | None] = mapped_column(Text)
    found_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    found_lat: Mapped[float | None] = mapped_column(Double)
    found_lon: Mapped[float | None] = mapped_column(Double)
    status: Mapped[CatStatus] = mapped_column(
        CatStatusType, nullable=False, server_default=CatStatus.IN_SHELTER.value
    )
    created_at: Mapped[dt.datetime] = _created_at()
    updated_at: Mapped[dt.datetime] = _updated_at()


class CatStatusHistory(Base):
    __tablename__ = "cat_status_history"

    history_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    cat_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cat.cat_id", ondelete="CASCADE"), nullable=False
    )
    old_status: Mapped[CatStatus | None] = mapped_column(CatStatusType)
    new_status: Mapped[CatStatus] = mapped_column(CatStatusType, nullable=False)
    changed_at: Mapped[dt.datetime] = mapped_column(
        TimestampTz, nullable=False, server_default=func.now()
    )


class Photo(Base):
    __tablename__ = "photo"
    __table_args__ = (
        CheckConstraint(
            "mime_type IN ('image/jpeg', 'image/png', 'image/webp')", name="photo_mime_type_check"
        ),
        CheckConstraint("width_px > 0", name="photo_width_px_check"),
        CheckConstraint("height_px > 0", name="photo_height_px_check"),
        Index("photo_cat_idx", "cat_id"),
        Index("photo_cat_hash_uq", "cat_id", "sha256", unique=True),
    )

    photo_id: Mapped[uuid.UUID] = _uuid_pk()
    cat_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cat.cat_id", ondelete="CASCADE"), nullable=False
    )
    storage_url: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(Text, nullable=False)
    width_px: Mapped[int | None] = mapped_column(Integer)
    height_px: Mapped[int | None] = mapped_column(Integer)
    uploaded_at: Mapped[dt.datetime] = mapped_column(
        TimestampTz, nullable=False, server_default=func.now()
    )


class EmbeddingModel(Base):
    __tablename__ = "embedding_model"
    __table_args__ = (
        UniqueConstraint("name", name="embedding_model_name_key"),
        CheckConstraint("dims BETWEEN 1 AND 4000", name="embedding_model_dims_check"),
    )

    model_id: Mapped[int] = mapped_column(SmallInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    dims: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[dt.datetime] = _created_at()


class PhotoEmbedding(Base):
    __tablename__ = "photo_embedding"
    __table_args__ = (
        Index(
            "photo_emb_clip_b32_hnsw",
            text("(embedding::vector(512)) vector_cosine_ops"),
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_where=text("model_id = 1 AND is_gallery"),
        ),
    )

    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photo.photo_id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("embedding_model.model_id"), primary_key=True
    )
    # NOT NULL has no default: the BEFORE INSERT trigger fills this in from photo.
    is_gallery: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=FetchedValue())
    # Dimension-less on purpose: models of different sizes share this column.
    embedding: Mapped[Any] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[dt.datetime] = _created_at()


class EmbeddingJob(Base):
    __tablename__ = "embedding_job"
    __table_args__ = (
        UniqueConstraint("photo_id", "model_id", name="embedding_job_photo_id_model_id_key"),
        Index(
            "embedding_job_pending_idx",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    job_id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photo.photo_id", ondelete="CASCADE"), nullable=False
    )
    model_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("embedding_model.model_id"), nullable=False
    )
    status: Mapped[JobStatus] = mapped_column(
        JobStatusType, nullable=False, server_default=JobStatus.PENDING.value
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _created_at()
    locked_at: Mapped[dt.datetime | None] = mapped_column(TimestampTz)
    finished_at: Mapped[dt.datetime | None] = mapped_column(TimestampTz)
