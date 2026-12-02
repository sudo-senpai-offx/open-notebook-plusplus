# Exponential Backoff with Jitter

Double the wait after each failure, add random jitter to spread retries. Prevents thundering herd when a service recovers and all clients retry simultaneously.
