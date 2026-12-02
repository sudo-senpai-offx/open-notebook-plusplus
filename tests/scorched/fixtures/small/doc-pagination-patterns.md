# Pagination Patterns

Offset pagination (LIMIT/OFFSET) degrades as offset grows because the database scans and discards rows. Keyset pagination (WHERE id > last_id ORDER BY id LIMIT n) uses an index and stays fast regardless of depth.
