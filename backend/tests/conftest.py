"""Shared fixtures: a throwaway database with the real migration applied, and test data."""

import datetime as dt
import uuid
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path

import pytest
from alembic.command import upgrade
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import get_db
from app.main import create_app
from app.models import Shelter

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _test_database_url() -> URL:
    configured = get_settings().test_database_url
    if not configured:
        pytest.fail("TEST_DATABASE_URL is not set. Copy .env.example to .env first.")
    url = make_url(configured)
    # The fixture drops this database, so refuse anything not clearly meant for tests.
    if not (url.database or "").endswith("_test"):
        pytest.fail(f"Refusing to use {url.database!r}: the name must end in '_test'.")
    return url


def _recreate_database(url: URL) -> None:
    maintenance = create_engine(
        url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 10},
    )
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{url.database}"'))
    maintenance.dispose()


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    """Alembic config pointed at the test database."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = _test_database_url().render_as_string(
        hide_password=False
    )
    config.attributes["configure_logging"] = False
    return config


@pytest.fixture(scope="session")
def db_engine(alembic_config: Config) -> Iterator[Engine]:
    """Create an empty test database, then apply the migrations to it."""
    url = _test_database_url()
    _recreate_database(url)
    upgrade(alembic_config, "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(db_engine: Engine) -> Iterator[sessionmaker[Session]]:
    """Session factory on an emptied database. Lookup tables are left in place."""
    with db_engine.begin() as connection:
        connection.execute(text("TRUNCATE shelter CASCADE"))
    yield sessionmaker(bind=db_engine, expire_on_commit=False)


@pytest.fixture
def media_root(tmp_path: Path) -> Path:
    return tmp_path / "media"


@pytest.fixture
def app(session_factory: sessionmaker[Session], media_root: Path, tmp_path: Path) -> FastAPI:
    """The application, using the test database and a temporary media folder."""

    def override_get_db() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    settings = Settings(
        database_url=str(session_factory.kw["bind"].url),
        media_root=media_root,
        frontend_dist=tmp_path / "no-build",
    )
    application = create_app(settings)
    application.dependency_overrides[get_db] = override_get_db
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """API client."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def make_shelter(session_factory: sessionmaker[Session]) -> Callable[[], Shelter]:
    """Return a function that inserts a shelter."""

    def build() -> Shelter:
        with session_factory() as session:
            shelter = Shelter(name=f"Shelter {uuid.uuid4()}", address="1 Main St", lat=40.0, lon=-74.0)
            session.add(shelter)
            session.commit()
            return shelter

    return build


def image_bytes(
    shade: int = 100, image_format: str = "JPEG", size: tuple[int, int] = (64, 48)
) -> bytes:
    """Return a small valid image. Different shades give different file contents."""
    buffer = BytesIO()
    Image.new("RGB", size, (shade, 50, 200)).save(buffer, format=image_format)
    return buffer.getvalue()


def upload(data: bytes, content_type: str = "image/jpeg") -> tuple[str, tuple[str, bytes, str]]:
    """Return one entry for the files= argument of a multipart request."""
    return ("images", ("photo.jpg", data, content_type))


FOUND_DATE = dt.date(2026, 1, 15).isoformat()
