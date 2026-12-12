# Database migrations, upgrade and rollback (v2.4)

## How schema changes work

The Python engine owns the schema (the Laravel gateway reads and writes the same tables).

* `init_db()` first runs SQLAlchemy `create_all` (creates **missing tables** only), then
  `app.core.migrations.migrate()`, which applies the ordered migrations in `MIGRATIONS` that are not yet recorded in
  the `schema_migration` table.
* Migrations are **additive only**: new columns (`ALTER TABLE … ADD COLUMN`, nullable), new indexes, new tables.
  Nothing is renamed, retyped or dropped, and existing rows are never rewritten (new columns stay NULL for old
  rows). Each migration is written for both SQLite and PostgreSQL.
* Each applied migration is recorded with a checksum of its definition. If a recorded migration's definition was
  changed afterwards, `migrate()` stops with an error instead of guessing.
* Running migrations again is a no-op, and they run automatically when the engine starts.

| Version | Content |
|---|---|
| 0001 | v2.3.2 baseline marker (schema as created by `create_all` up to v2.3.2) |
| 0002 | v2.4 pipeline: `live_device` heartbeat/agent/diagnostics/clock-offset/last-seq/token-expiry columns; `live_cell_observation` event_id (unique), seq, schema_version, batch_id, measurement/location source, location age, validation status/warnings, ingest latency, raw-record link, transition; indexes |

New v2.4 tables (created by `create_all`): `schema_migration`, `live_raw_record`, `live_ingest_batch`,
`live_rejected_record`, `live_heartbeat`, `field_session`, `network_baseline`.

Commands:

```bash
cd backend && source .venv/bin/activate
python -m app.setup --migration-status     # applied / PENDING per migration
python -m app.setup --migrate              # apply pending migrations (also done at engine start)
```

## Upgrade v2.3.x → v2.4.0

1. **Stop** the engine and the gateway.
2. **Back up**:
   * SQLite: `cp backend/data/cellguard.db backend/data/cellguard.db.v232.bak` (also the `-wal`/`-shm` files if
     present, or stop the engine first so they are merged), and copy `backend/data/evidence/` and `backend/data/keys/`.
   * PostgreSQL: `pg_dump -Fc -d cellguard -f cellguard_v232.dump`, plus the evidence and keys volumes.
3. `git pull` (or unpack `releases/CELLGUARD_v2.4.0.zip` over a copy of your installation, keeping `backend/data`,
   `backend/.env` and `gateway/.env`).
4. Dependencies: `./scripts/install_linux.sh` (it detects the existing install and runs `--migrate`), or manually
   `pip install -r backend/requirements.txt`, `composer install` in `gateway/`, `npm ci && npm run build` in
   `frontend/`, then `python -m app.setup --migrate`.
5. Start both services. Check `python -m app.setup --migration-status` shows 0001 and 0002 *applied*, and the
   dashboard header shows v2.4.0.
6. **Update the agent on each phone** (copy the new `tools/agent/cellguard_agent.py`). Old v2.3 agents keep working
   (schema v1 is still accepted), but without the queue, sequence numbers or heartbeats.

What you will see afterwards: all existing users, sensors, observations, alerts, cases, evidence and audit records
are unchanged. Observations recorded before the upgrade have no event_id/sequence/provenance (shown as "v1" in
Live Monitor's provenance column).

The upgrade was tested on a copy of a v2.3.2 database (`tests/test_v24_pipeline.py::test_migration_*` with the
v2.3.2 schema fixture, and on a real v2.3.2 SQLite file): row counts identical before and after, second run no-op.

## Rollback to v2.3.2

The v2.4 changes are additive, so v2.3.2 code runs on a migrated database (it ignores the extra columns and tables).
Two ways back:

* **Code only (keeps data collected with v2.4):** `git checkout 3e3dde9` (the last v2.3.2 commit), reinstall
  dependencies, start. New v2.4 tables/columns stay in the database unused. If you later return to v2.4 they are
  picked up again; migration records are still valid.
* **Full restore:** stop services, restore the backup from step 2 (copy the `.bak` file back, or
  `pg_restore --clean -d cellguard cellguard_v232.dump`), restore evidence/keys, check out `3e3dde9`. Data collected
  after the upgrade is lost in this case — export field sessions first if you need them.

After a rollback, put the **v2.3.2 agent** back on the phones as well. The v2.4 agent was tested only against a
v2.4 server; its queue keeps anything that is not acknowledged, so stop it before rolling back and nothing is lost.
