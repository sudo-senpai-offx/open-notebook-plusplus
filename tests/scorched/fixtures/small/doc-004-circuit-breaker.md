# Circuit Breaker Pattern

A circuit breaker prevents cascading failures by stopping requests to a
failing dependency. After N consecutive failures, the circuit opens and
all calls fail fast without attempting the remote call.

## States

### Closed

Normal operation. Requests pass through. Failure count resets after a
successful call.

### Open

The dependency is presumed down. All calls fail immediately without
contacting the remote service. After a timeout, the circuit moves to
half-open.

### Half-open

Allow a limited number of trial requests. If they succeed, close the
circuit. If any fail, reopen it.

## Configuration

Failure threshold: 5 consecutive failures. Reset timeout: 30 seconds.
Half-open max requests: 3. Tune based on the dependency's recovery
characteristics — a database that takes 2 minutes to fail over needs a
longer timeout than a cache that recovers in seconds.
