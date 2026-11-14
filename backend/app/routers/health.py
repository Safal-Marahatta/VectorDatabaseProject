"""Health check endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import ErrorResponse, ExtensionInfo, HealthResponse

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": ErrorResponse, "description": "The database is unreachable"}},
)
def health(db: Session = Depends(get_db)) -> HealthResponse:
    """Check the database connection and list the installed PostgreSQL extensions."""
    rows = db.execute(text("SELECT extname, extversion FROM pg_extension ORDER BY extname"))
    extensions = [ExtensionInfo(name=row.extname, version=row.extversion) for row in rows]
    return HealthResponse(status="ok", database="connected", extensions=extensions)
