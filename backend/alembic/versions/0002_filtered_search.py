"""Add a search function that filters during the nearest-neighbor scan.

search_cats_clip_b32 applies its radius, date and status filters after taking the nearest
photos, so a nearby cat outside the global top per_query_nn is silently lost. The new
function moves those filters inside the scan. The original stays for comparison.

Revision ID: 0002_filtered_search
Revises: 0001_initial_schema
"""

from alembic import op

revision = "0002_filtered_search"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE FUNCTION search_cats_clip_b32_filtered(
  query_vecs   vector(512)[],
  k            int     DEFAULT 10,
  lat          double precision DEFAULT NULL,
  lon          double precision DEFAULT NULL,
  radius_km    double precision DEFAULT NULL,
  found_after  date    DEFAULT NULL,
  per_query_nn int     DEFAULT 100
) RETURNS TABLE (cat_id uuid, score real, best_photo_id uuid)
LANGUAGE sql STABLE AS $$
  WITH nn AS (
    SELECT e.cat_id, e.photo_id,
           1 - (e.embedding::vector(512) <=> q.v) AS sim
    FROM unnest(query_vecs) AS q(v)
    CROSS JOIN LATERAL (
      SELECT p.cat_id, pe.photo_id, pe.embedding
      FROM photo_embedding pe
      JOIN photo p ON p.photo_id = pe.photo_id
      JOIN cat c ON c.cat_id = p.cat_id
      WHERE pe.model_id = 1 AND pe.is_gallery
        AND c.status = 'in_shelter'
        AND (found_after IS NULL OR c.found_date >= found_after)
        AND (radius_km IS NULL OR (
              c.found_lat IS NOT NULL
              AND earth_box(ll_to_earth(lat, lon), radius_km * 1000) @> ll_to_earth(c.found_lat, c.found_lon)
              AND earth_distance(ll_to_earth(lat, lon), ll_to_earth(c.found_lat, c.found_lon)) <= radius_km * 1000))
      ORDER BY pe.embedding::vector(512) <=> q.v
      LIMIT per_query_nn
    ) e
  ),
  per_cat AS (
    SELECT DISTINCT ON (nn.cat_id) nn.cat_id, nn.sim, nn.photo_id
    FROM nn ORDER BY nn.cat_id, nn.sim DESC
  )
  SELECT pc.cat_id, pc.sim::real, pc.photo_id
  FROM per_cat pc
  ORDER BY pc.sim DESC
  LIMIT k;
$$;
"""

DOWNGRADE = """
DROP FUNCTION search_cats_clip_b32_filtered(
  vector(512)[], int, double precision, double precision, double precision, date, int
);
"""


def upgrade() -> None:
    """Create the filtered search function."""
    op.execute(UPGRADE)


def downgrade() -> None:
    """Remove the filtered search function."""
    op.execute(DOWNGRADE)
