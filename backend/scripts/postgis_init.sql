-- CELLGUARD PostgreSQL/PostGIS hardening & spatial setup.
-- Applied automatically by app.core.db.init_db() after the ORM creates tables
-- (idempotent; safe to run repeatedly). Can also be run manually:
--   psql "$DATABASE_URL" -f scripts/postgis_init.sql
-- Statements are separated by lines containing only '--;;'.

CREATE EXTENSION IF NOT EXISTS postgis;
--;;
-- Spatial: generated geography column (WGS-84) + GiST index on cell sites.
ALTER TABLE cell_site ADD COLUMN IF NOT EXISTS geog geography(Point, 4326)
  GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography) STORED;
--;;
CREATE INDEX IF NOT EXISTS ix_cell_site_geog ON cell_site USING GIST (geog);
--;;
-- Measurement probes (nullable coordinates) for drive-test style data.
ALTER TABLE measurement ADD COLUMN IF NOT EXISTS probe_geog geography(Point, 4326)
  GENERATED ALWAYS AS (CASE WHEN probe_lat IS NULL OR probe_lon IS NULL THEN NULL
                       ELSE ST_SetSRID(ST_MakePoint(probe_lon, probe_lat), 4326)::geography END) STORED;
--;;
CREATE INDEX IF NOT EXISTS ix_measurement_probe_geog ON measurement USING GIST (probe_geog);
--;;
-- Append-only enforcement in the database itself (defence in depth on top of the
-- application's hash chains): audit and custody records can never be updated or deleted.
CREATE OR REPLACE FUNCTION cellguard_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'CELLGUARD: % on % is not permitted (append-only table)', TG_OP, TG_TABLE_NAME;
END $$;
--;;
DROP TRIGGER IF EXISTS trg_audit_append_only ON audit_event;
--;;
CREATE TRIGGER trg_audit_append_only BEFORE UPDATE OR DELETE ON audit_event
  FOR EACH ROW EXECUTE FUNCTION cellguard_append_only();
--;;
DROP TRIGGER IF EXISTS trg_custody_append_only ON custody_event;
--;;
CREATE TRIGGER trg_custody_append_only BEFORE UPDATE OR DELETE ON custody_event
  FOR EACH ROW EXECUTE FUNCTION cellguard_append_only();
--;;
-- Example spatial query (documentation): sites within 2 km of a point
-- SELECT site_label, ST_Distance(geog, ST_MakePoint(77.5946, 12.9716)::geography) AS m
--   FROM cell_site WHERE ST_DWithin(geog, ST_MakePoint(77.5946, 12.9716)::geography, 2000) ORDER BY m;
