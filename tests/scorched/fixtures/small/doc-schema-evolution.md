# Schema Evolution

Schema evolution changes a database schema without downtime. Additive changes (new columns, new tables) are safe. Removing columns requires a multi-step process: stop writing, backfill, then drop.
