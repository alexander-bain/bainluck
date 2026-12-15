# `#14074` / Decision `813` — Detached index build: `ix_probability_publications_event_rev_cover`

**PILLAR:** DISCOVER / INFRASTRUCTURE  
**SHIP:** Long game `/api/events/{id}/publications` cold first reads answer via an `Index Only Scan` over `(event_id, rev) INCLUDE (recorded_at, blend_probability)` in ~40–71 ms instead of reading thousands of interleaved 11 GB heap pages in 2–11 seconds.

Why detached `CREATE INDEX CONCURRENTLY` (gotcha #31): `probability_publications` holds `6,943,766` rows (`12 GB` total / `11 GB` heap) on production. `CREATE INDEX CONCURRENTLY` cannot run inside an Alembic transaction and must not hold Heroku's ~5-minute release phase; a plain `CREATE INDEX` takes an `ACCESS EXCLUSIVE` lock against live publication inserts.

## Pre-check (read-only)

```sql
SELECT c.relname, i.indisvalid, i.indisready, pg_size_pretty(pg_relation_size(c.oid)) AS size
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_class t ON t.oid = i.indrelid
WHERE t.relname = 'probability_publications'
  AND c.relname = 'ix_probability_publications_event_rev_cover';
```

## Build (detached one-off, autocommit — OUTSIDE any transaction block)

```sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_probability_publications_event_rev_cover
ON probability_publications (event_id, rev)
INCLUDE (recorded_at, blend_probability);
```

Built on `bainluck` via `heroku run:detached` (`run.2621`) in `296.02s`:
- `indisvalid = true`, `indisready = true`
- Size on disk: `344,408,064` bytes (`328 MB`) vs `262,603,339,443` bytes (`245 GB`) database (`0.13%`)
- `pg_get_indexdef`: `CREATE INDEX ix_probability_publications_event_rev_cover ON public.probability_publications USING btree (event_id, rev) INCLUDE (recorded_at, blend_probability)`

## Post-check (verify `indisvalid = true` and `indisready = true`)

```sql
SELECT c.relname, i.indisvalid, i.indisready,
       pg_relation_size(c.oid) AS size_bytes,
       pg_size_pretty(pg_relation_size(c.oid)) AS size
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_class t ON t.oid = i.indrelid
WHERE t.relname = 'probability_publications'
  AND c.relname = 'ix_probability_publications_event_rev_cover';
```

## Rollback / Invalid-Index Cleanup

```sql
DROP INDEX CONCURRENTLY IF EXISTS ix_probability_publications_event_rev_cover;
```
