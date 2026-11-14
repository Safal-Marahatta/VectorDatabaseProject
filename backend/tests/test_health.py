"""API behavior that exists from Phase 1: health, error shape, static serving."""

from collections.abc import Iterator
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import get_db
from app.main import create_app


def _settings(tmp_path: Path, frontend_dist: Path) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://unused",
        media_root=tmp_path / "media",
        frontend_dist=frontend_dist,
    )


def test_health_reports_database_and_extensions(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert {"vector", "cube", "earthdistance", "citext"} <= {e["name"] for e in body["extensions"]}


def test_health_returns_503_json_when_database_is_down(tmp_path: Path) -> None:
    dead_engine = create_engine(
        "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none",
        connect_args={"connect_timeout": 1},
    )
    factory = sessionmaker(bind=dead_engine)

    def override_get_db() -> Iterator[Session]:
        with factory() as session:
            yield session

    app = create_app(_settings(tmp_path, tmp_path / "no-build"))
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        response = test_client.get("/api/health")
    assert response.status_code == 503
    assert response.json() == {
        "error": {"code": "database_unavailable", "message": "The database is unavailable"}
    }


def test_unknown_api_path_uses_the_error_format(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_openapi_schema_is_served_under_api(client: TestClient) -> None:
    response = client.get("/api/openapi.json")
    assert response.status_code == 200
    assert "/api/health" in response.json()["paths"]


def test_openapi_never_documents_the_default_validation_error(client: TestClient) -> None:
    """Every 422 uses the shared error format, and the generated types must say so."""
    assert "HTTPValidationError" not in client.get("/api/openapi.json").text


def test_openapi_describes_uploads_as_binary_files(client: TestClient) -> None:
    schemas = client.get("/api/openapi.json").json()["components"]["schemas"]
    assert schemas["Body_search_api_search_post"]["properties"]["images"]["items"] == {
        "type": "string",
        "format": "binary",
    }


def _production_client(tmp_path: Path) -> TestClient:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>spa</title>", encoding="utf-8")
    return TestClient(create_app(_settings(tmp_path, dist)))


def test_production_build_falls_back_to_index_for_client_routes(tmp_path: Path) -> None:
    response = _production_client(tmp_path).get("/cats/123")
    assert response.status_code == 200
    assert "spa" in response.text


def test_production_build_keeps_json_404_for_api_paths(tmp_path: Path) -> None:
    response = _production_client(tmp_path).get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_production_build_returns_404_for_missing_asset_files(tmp_path: Path) -> None:
    assert _production_client(tmp_path).get("/assets/missing.js").status_code == 404
