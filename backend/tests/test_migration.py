"""The first migration must build everything in db/schema.sql, intact."""

import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import DBAPIError

EXPECTED_TABLES = {
    "shelter",
    "cat",
    "cat_status_history",
    "photo",
    "embedding_model",
    "photo_embedding",
    "embedding_job",
}
EXPECTED_VIEWS = {"v_cat_card", "v_embedding_progress"}
EXPECTED_MATERIALIZED_VIEWS = {"cat_centroid_clip_b32"}
EXPECTED_TRIGGERS = {
    "cat_updated_at",
    "cat_status_audit",
    "photo_embedding_check",
    "photo_enqueue",
}
SEARCH_FUNCTION_ARGS = (
    "query_vecs vector[], k integer, lat double precision, lon double precision, "
    "radius_km double precision, found_after date, per_query_nn integer"
)


def _user_tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names()) - {"alembic_version"}


def test_all_tables_exist(db_engine: Engine) -> None:
    assert _user_tables(db_engine) == EXPECTED_TABLES


def test_all_views_exist(db_engine: Engine) -> None:
    inspector = inspect(db_engine)
    assert set(inspector.get_view_names()) == EXPECTED_VIEWS
    assert set(inspector.get_materialized_view_names()) == EXPECTED_MATERIALIZED_VIEWS


def test_search_function_exists_with_expected_signature(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        args = connection.scalar(
            text(
                "SELECT pg_get_function_identity_arguments(oid) "
                "FROM pg_proc WHERE proname = 'search_cats_clip_b32'"
            )
        )
    assert args == SEARCH_FUNCTION_ARGS


def test_search_function_runs_on_empty_gallery(db_engine: Engine) -> None:
    query_vector = "[" + ",".join(["0.1"] * 512) + "]"
    with db_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT * FROM search_cats_clip_b32(ARRAY[CAST(:v AS vector(512))])"),
            {"v": query_vector},
        ).all()
    assert rows == []


def test_required_extensions_installed(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        versions = dict(connection.execute(text("SELECT extname, extversion FROM pg_extension")).all())
    assert {"vector", "cube", "earthdistance", "citext"} <= set(versions)
    major, minor = (int(part) for part in versions["vector"].split(".")[:2])
    assert (major, minor) >= (0, 8)


def test_triggers_exist(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        names = connection.scalars(
            text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
        ).all()
    assert set(names) == EXPECTED_TRIGGERS


def test_clip_hnsw_index_is_partial_on_gallery_photos(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        definition = connection.scalar(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'photo_emb_clip_b32_hnsw'")
        )
    assert "USING hnsw" in definition
    assert "(embedding)::vector(512)" in definition
    assert "vector_cosine_ops" in definition
    assert "model_id = 1" in definition
    assert "is_gallery" in definition


def test_seed_rows_inserted(db_engine: Engine) -> None:
    with db_engine.connect() as connection:
        model = connection.execute(
            text("SELECT model_id, name, dims, is_active FROM embedding_model")
        ).one()
    assert tuple(model) == (1, "clip-vit-b-32", 512, True)


def test_percent_signs_in_function_bodies_survive_the_migration(db_engine: Engine) -> None:
    """The file goes through SQLAlchemy and the driver, which both treat % specially."""
    with pytest.raises(DBAPIError, match="embedding has 3 dims, model 1 expects 512"):
        with db_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO photo_embedding (photo_id, model_id, embedding) "
                    "VALUES (gen_random_uuid(), 1, '[1,2,3]')"
                )
            )


def test_downgrade_removes_everything_and_upgrade_restores_it(
    db_engine: Engine, alembic_config: Config
) -> None:
    downgrade(alembic_config, "base")
    try:
        inspector = inspect(db_engine)
        assert _user_tables(db_engine) == set()
        assert inspector.get_view_names() == []
        assert inspector.get_materialized_view_names() == []
        with db_engine.connect() as connection:
            enum_types = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                    "WHERE t.typtype = 'e' AND n.nspname = 'public'"
                )
            )
        assert enum_types == 0
    finally:
        upgrade(alembic_config, "head")
    assert _user_tables(db_engine) == EXPECTED_TABLES
