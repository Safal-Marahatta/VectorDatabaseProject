"""Visual search: embed query photos and rank found cats with pgvector."""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas import Aggregation, SearchResult
from app.services.embedder import Embedder, l2_normalize, prepare_image
from app.services.storage import ValidatedImage

RESULT_LIMIT = 10
# 'mean' rescores this many of the cats nearest by best photo.
_MEAN_CANDIDATES = 100

_SET_ITERATIVE_SCAN = text("SET LOCAL hnsw.iterative_scan = relaxed_order")
_SET_EF_SEARCH = text("SET LOCAL hnsw.ef_search = 100")

_FILTERED_SEARCH = """
    search_cats_clip_b32_filtered(
        CAST(:query_vecs AS vector(512)[]),
        :limit,
        CAST(:lat AS double precision),
        CAST(:lon AS double precision),
        CAST(:radius_km AS double precision),
        CAST(:found_after AS date)
    )
"""

_RANK_BY_MAX = f"SELECT cat_id, score, best_photo_id FROM {_FILTERED_SEARCH}"

_RANK_BY_MEAN = f"""
    WITH candidates AS (
        SELECT cat_id FROM {_FILTERED_SEARCH}
    ),
    pairs AS (
        SELECT p.cat_id, p.photo_id,
               1 - (pe.embedding::vector(512) <=> q.v) AS sim
        FROM candidates c
        JOIN photo p ON p.cat_id = c.cat_id
        JOIN photo_embedding pe ON pe.photo_id = p.photo_id
        CROSS JOIN unnest(CAST(:query_vecs AS vector(512)[])) AS q(v)
        WHERE pe.model_id = 1 AND pe.is_gallery
    )
    SELECT cat_id, avg(sim)::real AS score,
           (array_agg(photo_id ORDER BY sim DESC))[1] AS best_photo_id
    FROM pairs
    GROUP BY cat_id
    ORDER BY score DESC
    LIMIT :k
"""

_RANK_BY_CENTROID = """
    SELECT nearest.cat_id, nearest.score, best.photo_id AS best_photo_id
    FROM (
        SELECT m.cat_id,
               (1 - (m.centroid <=> CAST(:query_vector AS vector(512))))::real AS score
        FROM cat_centroid_clip_b32 m
        JOIN cat c ON c.cat_id = m.cat_id
        WHERE c.status = 'in_shelter'
          AND (CAST(:found_after AS date) IS NULL OR c.found_date >= CAST(:found_after AS date))
          AND (CAST(:radius_km AS double precision) IS NULL OR (
                c.found_lat IS NOT NULL
                AND earth_distance(
                      ll_to_earth(CAST(:lat AS double precision), CAST(:lon AS double precision)),
                      ll_to_earth(c.found_lat, c.found_lon)
                    ) <= CAST(:radius_km AS double precision) * 1000))
        ORDER BY m.centroid <=> CAST(:query_vector AS vector(512))
        LIMIT :k
    ) AS nearest
    CROSS JOIN LATERAL (
        SELECT pe.photo_id
        FROM photo p
        JOIN photo_embedding pe ON pe.photo_id = p.photo_id
        WHERE p.cat_id = nearest.cat_id AND pe.model_id = 1 AND pe.is_gallery
        ORDER BY pe.embedding::vector(512) <=> CAST(:query_vector AS vector(512))
        LIMIT 1
    ) AS best
"""

_SELECT_RESULTS = """
    SELECT card.*, ranked.score AS similarity, best.storage_url AS best_photo_url,
           CASE WHEN CAST(:lat AS double precision) IS NOT NULL AND found.found_lat IS NOT NULL
                THEN earth_distance(
                       ll_to_earth(CAST(:lat AS double precision), CAST(:lon AS double precision)),
                       ll_to_earth(found.found_lat, found.found_lon)
                     ) / 1000
           END AS distance_km
    FROM ({ranking}) AS ranked
    JOIN v_cat_card AS card ON card.cat_id = ranked.cat_id
    JOIN cat AS found ON found.cat_id = ranked.cat_id
    JOIN photo AS best ON best.photo_id = ranked.best_photo_id
    ORDER BY ranked.score DESC
"""

# Only these fixed strings are ever placed in the SQL. Every value is a bound parameter.
_QUERIES = {
    Aggregation.MAX: text(_SELECT_RESULTS.format(ranking=_RANK_BY_MAX)),
    Aggregation.MEAN: text(_SELECT_RESULTS.format(ranking=_RANK_BY_MEAN)),
    Aggregation.CENTROID: text(_SELECT_RESULTS.format(ranking=_RANK_BY_CENTROID)),
}


@dataclass(frozen=True)
class SearchFilters:
    """Optional limits on a search. A location without a radius only adds distances."""

    lat: float | None = None
    lon: float | None = None
    radius_km: float | None = None
    found_after: dt.date | None = None


def embed_photos(images: Sequence[ValidatedImage], embedder: Embedder) -> np.ndarray:
    """Embed uploaded photos in memory. Nothing is written to disk or the database."""
    return embedder.embed([prepare_image(BytesIO(image.data)) for image in images])


def _to_vector(row: np.ndarray) -> str:
    return "[" + ",".join(map(str, row.tolist())) + "]"


def to_vector_array(vectors: np.ndarray) -> str:
    """Format vectors as a PostgreSQL array literal, to be sent as a bound parameter."""
    return "{" + ",".join(f'"{_to_vector(row)}"' for row in vectors) + "}"


def prepare_vector_search(db: Session) -> None:
    """Configure HNSW for the current transaction, so filters still return enough rows."""
    db.execute(_SET_ITERATIVE_SCAN)
    db.execute(_SET_EF_SEARCH)


def _centroid(vectors: np.ndarray) -> np.ndarray:
    return l2_normalize(vectors.mean(axis=0, keepdims=True))[0]


def search_cats(
    db: Session,
    vectors: np.ndarray,
    filters: SearchFilters = SearchFilters(),
    aggregation: Aggregation = Aggregation.MAX,
    k: int = RESULT_LIMIT,
) -> list[SearchResult]:
    """Return the found cats closest to the query vectors, best match first."""
    prepare_vector_search(db)
    params = {
        "query_vecs": to_vector_array(vectors),
        "query_vector": _to_vector(_centroid(vectors)),
        "k": k,
        "limit": _MEAN_CANDIDATES if aggregation == Aggregation.MEAN else k,
        "lat": filters.lat,
        "lon": filters.lon,
        "radius_km": filters.radius_km,
        "found_after": filters.found_after,
    }
    rows = db.execute(_QUERIES[aggregation], params).mappings()
    return [SearchResult(**{**row, "similarity": _clamp(row["similarity"])}) for row in rows]


def _clamp(score: float) -> float:
    """Keep rounding error and opposite vectors inside the documented 0-1 range."""
    return min(max(score, 0.0), 1.0)
