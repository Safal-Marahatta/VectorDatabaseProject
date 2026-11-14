"""FastAPI application: JSON API under /api, uploads under /media, built SPA at /."""

from pathlib import Path, PurePath
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.types import Scope

from app.config import Settings, get_settings
from app.errors import register_error_handlers
from app.routers import admin, cats, health, search, shelters

_BACKEND_ROOTS = (("api",), ("media",))


class SPAStaticFiles(StaticFiles):
    """Serve the built frontend, returning index.html for client-side routes."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        """Return the requested file, or index.html when the path is an SPA route."""
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and _is_spa_route(path):
                return await super().get_response("index.html", scope)
            raise


def _is_spa_route(path: str) -> bool:
    """Tell client-side routes apart from missing API paths and missing asset files."""
    # PurePath because StaticFiles hands over OS-style paths (backslashes on Windows).
    route = PurePath(path)
    is_backend_path = route.parts[:1] in _BACKEND_ROOTS
    return not is_backend_path and "." not in route.name


def _mount_static(app: FastAPI, media_root: Path, frontend_dist: Path) -> None:
    media_root.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=media_root), name="media")
    # The build only exists in production. In development Vite serves the frontend.
    if (frontend_dist / "index.html").is_file():
        app.mount("/", SPAStaticFiles(directory=frontend_dist, html=True), name="frontend")


def _mark_uploads_as_binary(node: Any) -> None:
    """Rewrite file fields as format: binary, the only form that gets a Swagger UI file picker."""
    if isinstance(node, dict):
        if node.get("contentMediaType") == "application/octet-stream":
            del node["contentMediaType"]
            node["format"] = "binary"
        for child in node.values():
            _mark_uploads_as_binary(child)
    elif isinstance(node, list):
        for child in node:
            _mark_uploads_as_binary(child)


def _enable_file_pickers_in_docs(app: FastAPI) -> None:
    generate_schema = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            _mark_uploads_as_binary(generate_schema())
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application. Tests can pass their own settings."""
    settings = settings or get_settings()
    app = FastAPI(
        title="Feline Finder API",
        version="0.1.0",
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    register_error_handlers(app)
    routers = (
        health.router,
        shelters.router,
        cats.router,
        search.router,
        admin.router,
    )
    for router in routers:
        app.include_router(router, prefix="/api")
    _enable_file_pickers_in_docs(app)
    _mount_static(app, settings.media_root, settings.frontend_dist)
    return app


app = create_app()
