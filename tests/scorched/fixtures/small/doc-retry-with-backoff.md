# Retry with Exponential Backoff

Retries with fixed intervals can cause thundering herd on recovery. Exponential backoff doubles the wait after each failure, with jitter to spread retry attempts across time. Cap the maximum delay.
