# Optimistic Locking

Optimistic locking uses version numbers to detect concurrent writes. Read a row with version 5, update with WHERE version = 5. If another transaction updated it first, the WHERE clause matches zero rows and the update fails; retry with fresh data.
