# Idempotency Keys

Idempotency keys make retries safe. The client sends a unique key with each request; the server tracks processed keys and returns the cached response for duplicates. Essential for payment APIs.
