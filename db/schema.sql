-- =====================================================================
--  Feline Finder — improved database schema
--  PostgreSQL 16 + pgvector 0.8, cube, earthdistance, citext
--
--  Design goals
--   1. Normalized to 3NF: shelters, cats and photos are their own entities.
--   2. Embeddings belong to PHOTOS (not cats), one row per (photo, model),
--      so several encoders (CLIP / DINOv2 / SigLIP) can coexist for experiments.
--   3. Postgres does the heavy lifting: constraints, triggers, a job queue
--      (FOR UPDATE SKIP LOCKED), geo search (earthdistance), ANN search (HNSW).
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS vector;         -- embeddings + HNSW
CREATE EXTENSION IF NOT EXISTS cube;           -- required by earthdistance
CREATE EXTENSION IF NOT EXISTS earthdistance;  -- radius search on lat/lon
CREATE EXTENSION IF NOT EXISTS citext;         -- case-insensitive emails
-- gen_random_uuid() is built in since PostgreSQL 13.

-- ---------------------------------------------------------------------
--  Enumerated types (small, stable value sets)
-- ---------------------------------------------------------------------
CREATE TYPE cat_sex      AS ENUM ('male', 'female', 'unknown');
CREATE TYPE coat_pattern  AS ENUM ('solid', 'tabby', 'tortoiseshell', 'calico',
                                   'bicolor', 'tuxedo', 'colorpoint', 'other', 'unknown');
CREATE TYPE cat_status    AS ENUM ('in_shelter', 'reunited', 'adopted', 'transferred', 'deceased');
CREATE TYPE job_status    AS ENUM ('pending', 'running', 'done', 'failed');

-- ---------------------------------------------------------------------
--  Shared trigger function: keep updated_at current
-- ---------------------------------------------------------------------
CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END $$;

-- =====================================================================
--  Shelters
-- =====================================================================
CREATE TABLE shelter (
  shelter_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text        NOT NULL,
  address     text        NOT NULL,
  phone       text,
  email       citext,
  lat         double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
  lon         double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (name, address)
);

-- =====================================================================
--  Found cats (shelter side)
-- =====================================================================
CREATE TABLE cat (
  cat_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  shelter_id      uuid        NOT NULL REFERENCES shelter(shelter_id) ON DELETE RESTRICT,
  intake_name     text,                          -- name the shelter gives it, if any
  sex             cat_sex     NOT NULL DEFAULT 'unknown',
  pattern         coat_pattern NOT NULL DEFAULT 'unknown',
  est_age_months  smallint    CHECK (est_age_months BETWEEN 0 AND 360),
  microchip_id    text,
  ear_tipped      boolean     NOT NULL DEFAULT false,   -- TNR marker
  description     text,
  found_date      date        NOT NULL CHECK (found_date <= CURRENT_DATE),
  found_lat       double precision CHECK (found_lat BETWEEN -90 AND 90),
  found_lon       double precision CHECK (found_lon BETWEEN -180 AND 180),
  status          cat_status  NOT NULL DEFAULT 'in_shelter',
  created_at      timestamptz NOT NULL DEFAULT now(),
  updated_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT found_loc_both_or_neither CHECK ((found_lat IS NULL) = (found_lon IS NULL))
);
-- A microchip number identifies exactly one cat (when present)
CREATE UNIQUE INDEX cat_microchip_uq ON cat (microchip_id) WHERE microchip_id IS NOT NULL;
CREATE INDEX cat_shelter_status_idx ON cat (shelter_id, status);
CREATE INDEX cat_found_date_idx     ON cat (found_date);
-- Geo index for "found within X km of this location"
CREATE INDEX cat_found_geo_idx ON cat USING gist (ll_to_earth(found_lat, found_lon))
  WHERE found_lat IS NOT NULL;
CREATE TRIGGER cat_updated_at BEFORE UPDATE ON cat
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- Audit trail: every status change is recorded automatically
CREATE TABLE cat_status_history (
  history_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  cat_id      uuid        NOT NULL REFERENCES cat(cat_id) ON DELETE CASCADE,
  old_status  cat_status,
  new_status  cat_status  NOT NULL,
  changed_at  timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION log_cat_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
    INSERT INTO cat_status_history (cat_id, old_status, new_status)
    VALUES (NEW.cat_id, CASE WHEN TG_OP = 'UPDATE' THEN OLD.status END, NEW.status);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER cat_status_audit AFTER INSERT OR UPDATE OF status ON cat
  FOR EACH ROW EXECUTE FUNCTION log_cat_status();

-- =====================================================================
--  Photos of found cats
-- =====================================================================
CREATE TABLE photo (
  photo_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cat_id       uuid        NOT NULL REFERENCES cat(cat_id) ON DELETE CASCADE,
  storage_url  text        NOT NULL,
  sha256       char(64)    NOT NULL,           -- dedupe identical uploads
  mime_type    text        NOT NULL CHECK (mime_type IN ('image/jpeg', 'image/png', 'image/webp')),
  width_px     integer     CHECK (width_px > 0),
  height_px    integer     CHECK (height_px > 0),
  uploaded_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX photo_cat_idx ON photo (cat_id);
-- the same image can't be uploaded twice for the same cat
CREATE UNIQUE INDEX photo_cat_hash_uq ON photo (cat_id, sha256);

-- =====================================================================
--  Embedding models & embeddings
-- =====================================================================
CREATE TABLE embedding_model (
  model_id    smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text     NOT NULL UNIQUE,      -- e.g. 'clip-vit-b-32'
  dims        smallint NOT NULL CHECK (dims BETWEEN 1 AND 4000),
  is_active   boolean  NOT NULL DEFAULT true,
  created_at  timestamptz NOT NULL DEFAULT now()
);
INSERT INTO embedding_model (name, dims) VALUES ('clip-vit-b-32', 512);

-- One embedding per (photo, model). The column is dimension-less `vector`
-- so models of different sizes share one table; each model gets its own
-- partial expression HNSW index (see bottom of file).
CREATE TABLE photo_embedding (
  photo_id    uuid     NOT NULL REFERENCES photo(photo_id) ON DELETE CASCADE,
  model_id    smallint NOT NULL REFERENCES embedding_model(model_id),
  is_gallery  boolean  NOT NULL,   -- set by trigger; the partial HNSW index filters on it
  embedding   vector   NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (photo_id, model_id)
);

-- Guard: vector length must match the model, and fill is_gallery from photo
CREATE FUNCTION check_photo_embedding() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected smallint;
BEGIN
  SELECT dims INTO expected FROM embedding_model WHERE model_id = NEW.model_id;
  IF vector_dims(NEW.embedding) <> expected THEN
    RAISE EXCEPTION 'embedding has % dims, model % expects %',
      vector_dims(NEW.embedding), NEW.model_id, expected;
  END IF;
  SELECT (cat_id IS NOT NULL) INTO NEW.is_gallery FROM photo WHERE photo_id = NEW.photo_id;
  RETURN NEW;
END $$;
CREATE TRIGGER photo_embedding_check BEFORE INSERT OR UPDATE ON photo_embedding
  FOR EACH ROW EXECUTE FUNCTION check_photo_embedding();

-- =====================================================================
--  Embedding job queue (replaces in-process background tasks)
--  Workers claim jobs with FOR UPDATE SKIP LOCKED -> safe with many workers
-- =====================================================================
CREATE TABLE embedding_job (
  job_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  photo_id    uuid       NOT NULL REFERENCES photo(photo_id) ON DELETE CASCADE,
  model_id    smallint   NOT NULL REFERENCES embedding_model(model_id),
  status      job_status NOT NULL DEFAULT 'pending',
  attempts    smallint   NOT NULL DEFAULT 0,
  last_error  text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  locked_at   timestamptz,
  finished_at timestamptz,
  UNIQUE (photo_id, model_id)
);
CREATE INDEX embedding_job_pending_idx ON embedding_job (created_at) WHERE status = 'pending';

-- New photo -> one pending job per active model, automatically
CREATE FUNCTION enqueue_embedding_jobs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO embedding_job (photo_id, model_id)
  SELECT NEW.photo_id, model_id FROM embedding_model WHERE is_active;
  RETURN NEW;
END $$;
CREATE TRIGGER photo_enqueue AFTER INSERT ON photo
  FOR EACH ROW EXECUTE FUNCTION enqueue_embedding_jobs();

-- =====================================================================
--  Vector indexes: one partial HNSW index per model.
--  Queries MUST repeat the same cast + WHERE to use the index.
-- =====================================================================
CREATE INDEX photo_emb_clip_b32_hnsw ON photo_embedding
  USING hnsw ((embedding::vector(512)) vector_cosine_ops)
  WITH (m = 16, ef_construction = 64)
  WHERE model_id = 1 AND is_gallery;

-- =====================================================================
--  Views
-- =====================================================================
-- What the results page shows for each cat
CREATE VIEW v_cat_card AS
SELECT c.cat_id, c.intake_name, c.sex, c.pattern, c.found_date, c.status,
       s.name AS shelter_name, s.address AS shelter_address, s.phone AS shelter_phone,
       (SELECT p.storage_url FROM photo p
         WHERE p.cat_id = c.cat_id ORDER BY p.uploaded_at LIMIT 1) AS cover_photo_url,
       (SELECT count(*) FROM photo p WHERE p.cat_id = c.cat_id)   AS photo_count
FROM cat c JOIN shelter s USING (shelter_id);

-- Admin dashboard: embedding pipeline health
CREATE VIEW v_embedding_progress AS
SELECT m.name AS model, j.status, count(*) AS jobs
FROM embedding_job j JOIN embedding_model m USING (model_id)
GROUP BY m.name, j.status;

-- One averaged, re-normalized vector per cat (for 'centroid' search strategy).
-- Refresh after bulk loads: REFRESH MATERIALIZED VIEW cat_centroid_clip_b32;
CREATE MATERIALIZED VIEW cat_centroid_clip_b32 AS
SELECT p.cat_id,
       l2_normalize(avg(pe.embedding::vector(512)))::vector(512) AS centroid  -- cast keeps dims for HNSW
FROM photo_embedding pe JOIN photo p USING (photo_id)
WHERE pe.model_id = 1 AND pe.is_gallery
GROUP BY p.cat_id;
CREATE UNIQUE INDEX cat_centroid_clip_b32_pk ON cat_centroid_clip_b32 (cat_id);
CREATE INDEX cat_centroid_clip_b32_hnsw ON cat_centroid_clip_b32
  USING hnsw (centroid vector_cosine_ops);

-- =====================================================================
--  Reference queries (used by the app)
-- =====================================================================
-- (1) Worker claims a batch of embedding jobs:
--   UPDATE embedding_job SET status = 'running', locked_at = now(), attempts = attempts + 1
--   WHERE job_id IN (SELECT job_id FROM embedding_job WHERE status = 'pending'
--                    ORDER BY created_at LIMIT 16 FOR UPDATE SKIP LOCKED)
--   RETURNING job_id, photo_id, model_id;
--
-- (2) Search: rank CATS by max similarity over (query photo x cat photo) pairs,
--     with optional filters. Turn on iterative scans so filtering after the
--     HNSW scan still returns enough rows (pgvector >= 0.8):
--   SET hnsw.iterative_scan = relaxed_order;
--   SET hnsw.ef_search = 100;   -- must be >= per_query_nn, default is only 40
--   then call search_cats_clip_b32() below.

-- Search function: query vectors in, ranked cats out (CLIP ViT-B/32 model)
CREATE FUNCTION search_cats_clip_b32(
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
    SELECT p.cat_id, e.photo_id,
           1 - (e.embedding::vector(512) <=> q.v) AS sim
    FROM unnest(query_vecs) AS q(v)
    CROSS JOIN LATERAL (
      SELECT pe.photo_id, pe.embedding
      FROM photo_embedding pe
      WHERE pe.model_id = 1 AND pe.is_gallery
      ORDER BY pe.embedding::vector(512) <=> q.v
      LIMIT per_query_nn
    ) e
    JOIN photo p ON p.photo_id = e.photo_id
  ),
  per_cat AS (
    SELECT DISTINCT ON (nn.cat_id) nn.cat_id, nn.sim, nn.photo_id
    FROM nn ORDER BY nn.cat_id, nn.sim DESC
  )
  SELECT pc.cat_id, pc.sim::real, pc.photo_id
  FROM per_cat pc JOIN cat c ON c.cat_id = pc.cat_id
  WHERE c.status = 'in_shelter'
    AND (found_after IS NULL OR c.found_date >= found_after)
    AND (radius_km IS NULL OR (
          c.found_lat IS NOT NULL
          AND earth_box(ll_to_earth(lat, lon), radius_km * 1000) @> ll_to_earth(c.found_lat, c.found_lon)
          AND earth_distance(ll_to_earth(lat, lon), ll_to_earth(c.found_lat, c.found_lon)) <= radius_km * 1000))
  ORDER BY pc.sim DESC
  LIMIT k;
$$;
