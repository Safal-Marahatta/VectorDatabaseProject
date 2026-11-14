"""Search found cats by photo. Open to anonymous visitors."""

import datetime as dt
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile

from app.db import DbSession
from app.errors import AppError, error_responses
from app.schemas import Aggregation, SearchResult
from app.services.embedder import Embedder, create_embedder
from app.services.search import SearchFilters, embed_photos, search_cats
from app.services.storage import read_uploads

router = APIRouter(tags=["search"])

MAX_SEARCH_IMAGES = 5

_embedder_lock = Lock()


def get_embedder(request: Request) -> Embedder:
    """Return the application's model, loading it on the first search only."""
    state = request.app.state
    with _embedder_lock:
        if getattr(state, "embedder", None) is None:
            state.embedder = create_embedder(state.settings)
    return state.embedder


def _search_filters(
    lat: Annotated[float | None, Form(ge=-90, le=90)] = None,
    lon: Annotated[float | None, Form(ge=-180, le=180)] = None,
    radius_km: Annotated[float | None, Form(gt=0)] = None,
    found_after: Annotated[dt.date | None, Form()] = None,
) -> SearchFilters:
    """Collect the optional filters and check that the location fields fit together."""
    if (lat is None) != (lon is None):
        raise AppError(422, "incomplete_location", "Provide both latitude and longitude, or neither")
    if radius_km is not None and lat is None:
        raise AppError(422, "location_required", "A search radius needs a latitude and longitude")
    return SearchFilters(lat, lon, radius_km, found_after)


@router.post(
    "/search",
    response_model=list[SearchResult],
    responses=error_responses(413, 415, 422),
)
def search(
    db: DbSession,
    embedder: Annotated[Embedder, Depends(get_embedder)],
    images: Annotated[list[UploadFile], File()],
    filters: Annotated[SearchFilters, Depends(_search_filters)],
    aggregation: Aggregation = Aggregation.MAX,
) -> list[SearchResult]:
    """Find the found cats most similar to 1-5 photos. The photos are not stored."""
    validated = read_uploads(images, MAX_SEARCH_IMAGES)
    return search_cats(db, embed_photos(validated, embedder), filters, aggregation)
