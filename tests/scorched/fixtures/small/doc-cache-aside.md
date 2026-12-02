# Cache-Aside Pattern

The application reads from cache, falls back to the database on miss, and writes to both. The cache is not the system of record; the database is. Handle cache misses gracefully and invalidate on write.
