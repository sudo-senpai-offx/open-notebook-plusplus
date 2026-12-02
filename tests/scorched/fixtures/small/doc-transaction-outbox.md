# Transaction Outbox Pattern

The outbox pattern writes events to a table in the same database transaction as business data. A separate process reads the outbox and publishes events. Guarantees atomicity without distributed transactions.
