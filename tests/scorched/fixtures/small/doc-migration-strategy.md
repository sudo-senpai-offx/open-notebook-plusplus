# Database Migration Strategy

Zero-downtime migrations expand then contract: deploy code that writes to both old and new schema, backfill data, then migrate reads to the new schema, and finally drop the old. Each step is independently rollback-able.
