# Zero-Downtime Schema Migration

Run migrations in phases: add new columns (backward compatible), backfill data, switch reads/writes, remove old columns. Each phase is independently deployable and rollback-able.
