# Webhook Retry Logic

Webhook deliveries can fail (receiver down, network). Retry with exponential backoff and a maximum attempt count. Log failed deliveries for manual retry. Idempotent receivers tolerate duplicate deliveries.
