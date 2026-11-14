"""The SQLAlchemy models must match what db/schema.sql actually creates."""

import enum

import pytest
from sqlalchemy import CheckConstraint, Engine, Table, UniqueConstraint, inspect, text
from sqlalchemy.dialects import postgresql

from app import models

TABLES = sorted(models.Base.metadata.tables.values(), key=lambda table: table.name)
ENUMS: dict[str, type[enum.StrEnum]] = {
    "cat_sex": models.CatSex,
    "coat_pattern": models.CoatPattern,
    "cat_status": models.CatStatus,
    "job_status": models.JobStatus,
}


def _table_id(table: Table) -> str:
    return table.name


def _model_type(table: Table, column_name: str) -> str:
    compiled = table.c[column_name].type.compile(dialect=postgresql.dialect())
    return compiled.lower().replace(", ", ",").replace("char(", "character(")


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_columns_match(db_engine: Engine, table: Table) -> None:
    with db_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT attname, format_type(atttypid, atttypmod) AS type, attnotnull "
                "FROM pg_attribute WHERE attrelid = to_regclass(:table) "
                "AND attnum > 0 AND NOT attisdropped"
            ),
            {"table": table.name},
        ).all()
    database = {row.attname: (row.type, row.attnotnull) for row in rows}
    modeled = {
        column.name: (_model_type(table, column.name), not column.nullable)
        for column in table.columns
    }
    assert modeled == database


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_primary_key_matches(db_engine: Engine, table: Table) -> None:
    database = inspect(db_engine).get_pk_constraint(table.name)["constrained_columns"]
    assert [column.name for column in table.primary_key.columns] == database


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_foreign_keys_match(db_engine: Engine, table: Table) -> None:
    database = {
        (
            fk["constrained_columns"][0],
            f'{fk["referred_table"]}.{fk["referred_columns"][0]}',
            fk["options"].get("ondelete"),
        )
        for fk in inspect(db_engine).get_foreign_keys(table.name)
    }
    modeled = {
        (fk.parent.name, fk.target_fullname, fk.ondelete) for fk in table.foreign_keys
    }
    assert modeled == database


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_check_constraint_names_match(db_engine: Engine, table: Table) -> None:
    database = {check["name"] for check in inspect(db_engine).get_check_constraints(table.name)}
    modeled = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
    assert modeled == database


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_unique_constraint_names_match(db_engine: Engine, table: Table) -> None:
    database = {unique["name"] for unique in inspect(db_engine).get_unique_constraints(table.name)}
    modeled = {c.name for c in table.constraints if isinstance(c, UniqueConstraint)}
    assert modeled == database


@pytest.mark.parametrize("table", TABLES, ids=_table_id)
def test_index_names_match(db_engine: Engine, table: Table) -> None:
    with db_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, i.indisunique FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass(:table) AND NOT EXISTS "
                "(SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid)"
            ),
            {"table": table.name},
        ).all()
    modeled = {(index.name, index.unique or False) for index in table.indexes}
    assert modeled == {(row.relname, row.indisunique) for row in rows}


@pytest.mark.parametrize("type_name", sorted(ENUMS))
def test_enum_values_match(db_engine: Engine, type_name: str) -> None:
    with db_engine.connect() as connection:
        labels = connection.scalars(
            text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = :name ORDER BY e.enumsortorder"
            ),
            {"name": type_name},
        ).all()
    assert [member.value for member in ENUMS[type_name]] == labels
