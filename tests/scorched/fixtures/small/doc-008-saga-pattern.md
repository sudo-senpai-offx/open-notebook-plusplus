# Saga Pattern

A saga manages a distributed transaction across multiple services without
a two-phase commit. Each step is a local transaction; if any step fails,
compensating transactions undo the completed steps.

## Choreography vs orchestration

Choreography: each service emits events and reacts to others' events.
No central coordinator, but hard to trace the overall flow.

Orchestration: a central saga manager tells each service what to do.
Easier to observe, but the orchestrator is a single point of failure.