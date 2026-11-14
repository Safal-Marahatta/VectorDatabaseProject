"""Reading found cats and shelters, and the database rules that protect them."""

import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models import Shelter
from tests.conftest import FOUND_DATE, image_bytes

Sessions = sessionmaker[Session]
MakeCat = Callable[..., uuid.UUID]


@pytest.fixture
def shelter(make_shelter: Callable[[], Shelter]) -> Shelter:
    return make_shelter()


@pytest.fixture
def make_cat(session_factory: Sessions, shelter: Shelter) -> MakeCat:
    """Return a function that inserts a cat, with optional photos."""

    def build(
        name: str | None = None,
        shelter_id: uuid.UUID | None = None,
        status: str = "in_shelter",
        photos: int = 0,
        microchip: str | None = None,
    ) -> uuid.UUID:
        with session_factory() as session:
            cat_id = session.scalar(
                text(
                    "INSERT INTO cat (shelter_id, found_date, intake_name, status, microchip_id) "
                    "VALUES (:s, :d, :n, CAST(:status AS cat_status), :m) RETURNING cat_id"
                ),
                {
                    "s": shelter_id or shelter.shelter_id,
                    "d": FOUND_DATE,
                    "n": name,
                    "status": status,
                    "m": microchip,
                },
            )
            for index in range(photos):
                session.execute(
                    text(
                        "INSERT INTO photo (cat_id, storage_url, sha256, mime_type, uploaded_at) "
                        "VALUES (:c, :u, md5(random()::text) || md5(random()::text), 'image/jpeg', "
                        "clock_timestamp())"
                    ),
                    {"c": cat_id, "u": f"/media/cats/{cat_id}/{index}.jpg"},
                )
            session.commit()
        return cat_id

    return build


def _count(sessions: Sessions, query: str) -> int:
    with sessions() as session:
        return session.scalar(text(f"SELECT count(*) FROM {query}"))


def test_lookup_lists(client: TestClient) -> None:
    enums = client.get("/api/enums").json()
    assert enums["sexes"] == ["male", "female", "unknown"]
    assert "tabby" in enums["patterns"]
    assert "in_shelter" in enums["statuses"]


def test_cat_detail_shows_photos_and_history(client: TestClient, make_cat: MakeCat) -> None:
    cat_id = make_cat("Biscuit", photos=2)

    body = client.get(f"/api/cats/{cat_id}").json()

    assert body["intake_name"] == "Biscuit"
    assert body["photo_count"] == 2
    assert len(body["photos"]) == 2
    assert [(e["old_status"], e["new_status"]) for e in body["status_history"]] == [
        (None, "in_shelter")
    ]


def test_first_photo_is_the_cover(client: TestClient, make_cat: MakeCat) -> None:
    body = client.get(f"/api/cats/{make_cat(photos=3)}").json()
    assert body["cover_photo_url"] == body["photos"][0]["url"]
    assert body["cover_photo_url"].endswith("/0.jpg")


def test_microchip_number_is_never_returned(client: TestClient, make_cat: MakeCat) -> None:
    response = client.get(f"/api/cats/{make_cat(microchip='985112345678903')}")
    assert "microchip_id" not in response.json()
    assert "985112345678903" not in response.text


def test_missing_cat_is_404(client: TestClient) -> None:
    response = client.get(f"/api/cats/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "cat_not_found"


def test_malformed_cat_id_is_422(client: TestClient) -> None:
    assert client.get("/api/cats/not-a-uuid").status_code == 422


@pytest.mark.parametrize("method", ["post", "patch", "delete"])
def test_cats_cannot_be_changed_through_the_api(
    client: TestClient, make_cat: MakeCat, method: str
) -> None:
    url = "/api/cats" if method == "post" else f"/api/cats/{make_cat()}"
    assert getattr(client, method)(url).status_code in (404, 405)


def test_uploaded_files_are_served_from_media(client: TestClient, media_root: Path) -> None:
    data = image_bytes(77)
    (media_root / "cats").mkdir(parents=True)
    (media_root / "cats" / "a.jpg").write_bytes(data)
    assert client.get("/media/cats/a.jpg").content == data


def test_get_shelter(client: TestClient, shelter: Shelter) -> None:
    assert client.get(f"/api/shelters/{shelter.shelter_id}").json()["name"] == shelter.name


def test_list_is_paginated_newest_first_with_total(
    client: TestClient, make_cat: MakeCat, shelter: Shelter
) -> None:
    for index in range(5):
        make_cat(f"Cat {index}")
    url = f"/api/shelters/{shelter.shelter_id}/cats"
    first = client.get(url, params={"page_size": 2}).json()
    third = client.get(url, params={"page_size": 2, "page": 3}).json()
    assert (first["total"], first["page"], first["page_size"]) == (5, 1, 2)
    assert [item["intake_name"] for item in first["items"]] == ["Cat 4", "Cat 3"]
    assert [item["intake_name"] for item in third["items"]] == ["Cat 0"]


def test_list_filters_by_status_and_shelter(
    client: TestClient,
    make_cat: MakeCat,
    shelter: Shelter,
    make_shelter: Callable[[], Shelter],
) -> None:
    adopted = make_cat(status="adopted")
    make_cat()
    make_cat(shelter_id=make_shelter().shelter_id)

    url = f"/api/shelters/{shelter.shelter_id}/cats"
    assert client.get(url).json()["total"] == 2
    filtered = client.get(url, params={"status": "adopted"}).json()
    assert [item["cat_id"] for item in filtered["items"]] == [str(adopted)]


def test_list_for_unknown_shelter_is_404(client: TestClient) -> None:
    assert client.get(f"/api/shelters/{uuid.uuid4()}/cats").status_code == 404


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 0}, {"page_size": 101}])
def test_list_rejects_bad_paging(
    client: TestClient, shelter: Shelter, params: dict[str, int]
) -> None:
    response = client.get(f"/api/shelters/{shelter.shelter_id}/cats", params=params)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_new_photo_queues_an_embedding_job(session_factory: Sessions, make_cat: MakeCat) -> None:
    make_cat(photos=2)
    assert _count(session_factory, "embedding_job WHERE status = 'pending'") == 2


def test_status_change_is_logged_by_the_trigger(
    client: TestClient, session_factory: Sessions, make_cat: MakeCat
) -> None:
    cat_id = make_cat()
    with session_factory() as session:
        session.execute(text("UPDATE cat SET status = 'adopted' WHERE cat_id = :c"), {"c": cat_id})
        session.commit()
    body = client.get(f"/api/cats/{cat_id}").json()
    assert [(e["old_status"], e["new_status"]) for e in body["status_history"]] == [
        (None, "in_shelter"),
        ("in_shelter", "adopted"),
    ]
    assert body["updated_at"] > body["created_at"]


def test_deleting_a_cat_removes_its_photos_and_jobs(
    session_factory: Sessions, make_cat: MakeCat
) -> None:
    cat_id = make_cat(photos=2)
    with session_factory() as session:
        session.execute(text("DELETE FROM cat WHERE cat_id = :c"), {"c": cat_id})
        session.commit()
    assert _count(session_factory, "photo") == 0
    assert _count(session_factory, "embedding_job") == 0


def test_duplicate_microchip_is_refused(session_factory: Sessions, make_cat: MakeCat) -> None:
    make_cat(microchip="123")
    with pytest.raises(IntegrityError, match="cat_microchip_uq"):
        make_cat(microchip="123")


def test_missing_microchips_do_not_collide(make_cat: MakeCat) -> None:
    make_cat()
    make_cat()


def test_same_image_cannot_be_stored_twice_for_a_cat(
    session_factory: Sessions, make_cat: MakeCat
) -> None:
    cat_id = make_cat()
    insert = text(
        "INSERT INTO photo (cat_id, storage_url, sha256, mime_type) "
        "VALUES (:c, :u, repeat('a', 64), 'image/jpeg')"
    )
    with session_factory() as session:
        session.execute(insert, {"c": cat_id, "u": "/media/1.jpg"})
        session.commit()
    with session_factory() as session, pytest.raises(IntegrityError, match="photo_cat_hash_uq"):
        session.execute(insert, {"c": cat_id, "u": "/media/2.jpg"})


def test_every_photo_needs_a_cat(session_factory: Sessions) -> None:
    with session_factory() as session, pytest.raises(DBAPIError, match="cat_id"):
        session.execute(
            text(
                "INSERT INTO photo (cat_id, storage_url, sha256, mime_type) "
                "VALUES (NULL, 'x', repeat('b', 64), 'image/png')"
            )
        )
