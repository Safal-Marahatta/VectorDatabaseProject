"""Create the initial schema by executing db/schema.sql.

Revision ID: 0001_initial_schema
Revises:
"""

from pathlib import Path

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_PATH = Path(__file__).resolve().parents[3] / "db" / "schema.sql"

# Extensions are left installed: schema.sql uses IF NOT EXISTS, so it may not have created them.
DROP_SCHEMA = """
DROP FUNCTION search_cats_clip_b32(
  vector(512)[], int, double precision, double precision, double precision, date, int
);
DROP MATERIALIZED VIEW cat_centroid_clip_b32;
DROP VIEW v_embedding_progress;
DROP VIEW v_cat_card;
DROP TABLE embedding_job;
DROP TABLE photo_embedding;
DROP TABLE embedding_model;
DROP TABLE photo;
DROP TABLE cat_status_history;
DROP TABLE cat;
DROP TABLE shelter;
DROP FUNCTION enqueue_embedding_jobs();
DROP FUNCTION check_photo_embedding();
DROP FUNCTION log_cat_status();
DROP FUNCTION set_updated_at();
DROP TYPE job_status;
DROP TYPE cat_status;
DROP TYPE coat_pattern;
DROP TYPE cat_sex;
"""


def upgrade() -> None:
    """Run db/schema.sql, the single source of truth for the schema."""
    op.execute(SCHEMA_PATH.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Remove everything schema.sql created."""
    op.execute(DROP_SCHEMA)
