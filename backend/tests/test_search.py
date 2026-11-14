"""POST /api/search against real PostgreSQL, with a stand-in for the CLIP model."""

import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.models import Cat, Photo, Shelter
from tests.conftest import FOUND_DATE, image_bytes, upload

DIM = 512


class UnitVectorEmbedder:
    """Returns the same chosen unit vector for every image."""

    dim = DIM

    def __init__(self, axis: int = 0) -> None:
        self._axis = axis

    def embed(self, images: Sequence[Image.Image]) -> np.ndarray:
        vectors = np.zeros((len(images), DIM), dtype=np.float32)
        vectors[:, self._axis] = 1.0
        return vectors


@pytest.fixture(autouse=True)
def fake_model(app: FastAPI) -> None:
    app.state.embedder = UnitVectorEmbedder()


AddCat = Callable[..., uuid.UUID]
NEAR = (40.0, -74.0)
FAR = (51.5, -0.1)


def _unit(axis: int, weight: float = 1.0) -> list[float]:
    """A unit vector whose cosine similarity with axis 0 is `weight` when axis is not 0."""
    vector = [0.0] * DIM
    if axis == 0 or weight == 1.0:
        vector[axis] = 1.0
    else:
        vector[0] = weight
        vector[axis] = (1 - weight**2) ** 0.5
    return vector


@pytest.fixture
def add_cat(
    session_factory: sessionmaker[Session], make_shelter: Callable[[], Shelter]
) -> AddCat:
    """Return a function that inserts a found cat with one or more embedded photos."""
    shelter_id = make_shelter().shelter_id

    def build(
        axis: int,
        name: str,
        location: tuple[float, float] | None = None,
        found_date: str = FOUND_DATE,
        vectors: Sequence[list[float]] | None = None,
    ) -> uuid.UUID:
        lat, lon = location or (None, None)
        with session_factory() as session:
            cat = Cat(
                shelter_id=shelter_id,
                found_date=found_date,
                intake_name=name,
                found_lat=lat,
                found_lon=lon,
            )
            session.add(cat)
            session.flush()
            for index, vector in enumerate(vectors or [_unit(axis)]):
                photo = Photo(
                    cat_id=cat.cat_id,
                    storage_url=f"/media/cats/{cat.cat_id}/{'abcde'[index]}.jpg",
                    sha256=uuid.uuid4().hex * 2,
                    mime_type="image/jpeg",
                )
                session.add(photo)
                session.flush()
                session.execute(
                    text(
                        "INSERT INTO photo_embedding (photo_id, model_id, embedding) "
                        "VALUES (:photo_id, 1, CAST(:embedding AS vector))"
                    ),
                    {"photo_id": photo.photo_id, "embedding": str(vector)},
                )
            session.commit()
            return cat.cat_id

    return build


def _search(client: TestClient, query: str = "", **form: str) -> list[dict]:
    response = client.post(f"/api/search{query}", files=[upload(image_bytes())], data=form)
    assert response.status_code == 200, response.text
    return response.json()


def _names(results: list[dict]) -> list[str]:
    return [result["intake_name"] for result in results]


def _refresh_centroids(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        session.execute(text("REFRESH MATERIALIZED VIEW cat_centroid_clip_b32"))
        session.commit()


def test_radius_keeps_only_nearby_cats_and_reports_distance(
    client: TestClient, add_cat: AddCat
) -> None:
    add_cat(0, "London", FAR)
    add_cat(1, "Local", NEAR)
    add_cat(2, "NoLocation")

    results = _search(client, lat="40.1", lon="-74.0", radius_km="50")

    assert _names(results) == ["Local"]
    assert results[0]["distance_km"] == pytest.approx(11.1, abs=0.2)


def test_location_without_radius_adds_distances_but_filters_nothing(
    client: TestClient, add_cat: AddCat
) -> None:
    add_cat(0, "London", FAR)
    add_cat(1, "NoLocation")

    results = _search(client, lat="40.0", lon="-74.0")

    assert _names(results) == ["London", "NoLocation"]
    assert results[0]["distance_km"] > 5000
    assert results[1]["distance_km"] is None


def test_distance_is_null_without_a_search_location(client: TestClient, add_cat: AddCat) -> None:
    add_cat(0, "Local", NEAR)
    assert _search(client)[0]["distance_km"] is None


def test_found_after_excludes_older_cats(client: TestClient, add_cat: AddCat) -> None:
    add_cat(0, "Old", found_date="2025-01-01")
    add_cat(1, "Recent", found_date="2026-02-01")
    assert _names(_search(client, found_after="2026-01-01")) == ["Recent"]


def test_cats_no_longer_in_the_shelter_are_not_returned(
    client: TestClient, add_cat: AddCat, session_factory: sessionmaker[Session]
) -> None:
    gone = add_cat(0, "Adopted")
    add_cat(1, "Here")
    with session_factory() as session:
        session.execute(
            text("UPDATE cat SET status = 'adopted' WHERE cat_id = :c"), {"c": gone}
        )
        session.commit()
    assert _names(_search(client)) == ["Here"]


@pytest.mark.parametrize(
    ("form", "code"),
    [
        ({"lat": "40.0"}, "incomplete_location"),
        ({"lon": "-74.0"}, "incomplete_location"),
        ({"radius_km": "10"}, "location_required"),
        ({"lat": "91", "lon": "0"}, "validation_error"),
        ({"lat": "0", "lon": "181"}, "validation_error"),
        ({"lat": "0", "lon": "0", "radius_km": "0"}, "validation_error"),
        ({"found_after": "not-a-date"}, "validation_error"),
    ],
)
def test_bad_filters_are_rejected(client: TestClient, form: dict[str, str], code: str) -> None:
    response = client.post("/api/search", files=[upload(image_bytes())], data=form)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_unknown_aggregation_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/search?aggregation=median", files=[upload(image_bytes())]
    )
    assert response.status_code == 422


def test_max_and_mean_rank_differently(client: TestClient, add_cat: AddCat) -> None:
    # Spiky has one perfect photo and one unrelated. Steady has two good photos.
    add_cat(0, "Spiky", vectors=[_unit(0), _unit(1)])
    add_cat(0, "Steady", vectors=[_unit(2, 0.9), _unit(3, 0.9)])

    by_max = _search(client, "?aggregation=max")
    by_mean = _search(client, "?aggregation=mean")

    assert _names(by_max) == ["Spiky", "Steady"]
    assert by_max[0]["similarity"] == pytest.approx(1.0)
    assert _names(by_mean) == ["Steady", "Spiky"]
    assert by_mean[0]["similarity"] == pytest.approx(0.9, abs=0.001)
    assert by_mean[1]["similarity"] == pytest.approx(0.5, abs=0.001)


def test_mean_returns_the_best_matching_photo(client: TestClient, add_cat: AddCat) -> None:
    cat_id = add_cat(0, "Two", vectors=[_unit(1), _unit(0)])
    assert _search(client, "?aggregation=mean")[0]["best_photo_url"] == (
        f"/media/cats/{cat_id}/b.jpg"
    )


def test_centroid_uses_the_averaged_vector_and_respects_filters(
    client: TestClient, add_cat: AddCat, session_factory: sessionmaker[Session]
) -> None:
    add_cat(0, "Aligned", NEAR)
    add_cat(1, "Other", NEAR)
    add_cat(0, "Distant", FAR)
    _refresh_centroids(session_factory)

    results = _search(client, "?aggregation=centroid", lat="40.0", lon="-74.0", radius_km="50")

    assert _names(results) == ["Aligned", "Other"]
    assert results[0]["similarity"] == pytest.approx(1.0)
    assert results[0]["best_photo_url"].endswith("/a.jpg")


def test_centroid_cannot_see_new_cats_until_the_view_is_refreshed(
    client: TestClient, add_cat: AddCat, session_factory: sessionmaker[Session]
) -> None:
    _refresh_centroids(session_factory)
    add_cat(0, "Brand new")
    assert _search(client, "?aggregation=centroid") == []
    _refresh_centroids(session_factory)
    assert _names(_search(client, "?aggregation=centroid")) == ["Brand new"]


def test_filtered_function_finds_nearby_cats_the_original_loses(
    add_cat: AddCat, session_factory: sessionmaker[Session]
) -> None:
    """The bug the new function fixes: filtering after the nearest-neighbor limit."""
    add_cat(0, "ClosestButFar", FAR)
    nearby = add_cat(1, "NearbyLookalike", NEAR)
    query = (
        "SELECT cat_id FROM {function}(ARRAY[CAST(:v AS vector(512))], 10, "
        "40.0::float8, -74.0::float8, 50::float8, NULL::date, 1)"
    )
    with session_factory() as session:
        params = {"v": str(_unit(0))}
        original = session.execute(
            text(query.format(function="search_cats_clip_b32")), params
        ).all()
        filtered = session.execute(
            text(query.format(function="search_cats_clip_b32_filtered")), params
        ).all()
    assert original == []
    assert [row.cat_id for row in filtered] == [nearby]


def test_search_ranks_the_closest_cat_first(client: TestClient, add_cat: AddCat) -> None:
    add_cat(1, "Far")
    near = add_cat(0, "Near")

    response = client.post("/api/search", files=[upload(image_bytes())])

    assert response.status_code == 200
    results = response.json()
    assert [result["intake_name"] for result in results] == ["Near", "Far"]
    assert results[0]["cat_id"] == str(near)
    assert results[0]["similarity"] == pytest.approx(1.0)
    assert results[0]["best_photo_url"] == f"/media/cats/{near}/a.jpg"
    assert results[1]["similarity"] == pytest.approx(0.0)


def test_search_with_no_cats_returns_an_empty_list(client: TestClient) -> None:
    response = client.post("/api/search", files=[upload(image_bytes())])
    assert response.status_code == 200
    assert response.json() == []


def test_search_does_not_store_the_photo(
    client: TestClient, media_root: Path, session_factory: sessionmaker[Session]
) -> None:
    client.post("/api/search", files=[upload(image_bytes())])

    assert not [path for path in media_root.rglob("*") if path.is_file()]
    with session_factory() as session:
        assert session.scalar(text("SELECT count(*) FROM photo")) == 0


def test_search_rejects_more_than_five_photos(client: TestClient) -> None:
    files = [upload(image_bytes(shade)) for shade in range(6)]
    response = client.post("/api/search", files=files)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "too_many_images"


def test_search_requires_a_photo(client: TestClient) -> None:
    response = client.post("/api/search")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_search_rejects_a_file_that_is_not_an_image(client: TestClient) -> None:
    response = client.post("/api/search", files=[upload(b"not an image")])
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_image"
