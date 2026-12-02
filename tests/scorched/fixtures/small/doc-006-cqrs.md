# Command Query Responsibility Segregation

CQRS separates read and write operations into different models. Writes
update a canonical model; reads query a denormalized read model optimized
for the query pattern.

## Why separate

Read and write workloads have different access patterns. Writes need
consistency and validation. Reads need speed and flexibility. Combining
them forces compromises: either the write model carries indexes for
queries it does not need, or the read model contends with write locks.

## Implementation

The write model emits events on every state change. Read models subscribe
to those events and project their own denormalized views. A read model
can be rebuilt from the event log if it drifts, making the system
self-healing.

## Trade-offs

Eventual consistency: a read may not reflect a write that just completed.
Clients must tolerate stale reads or accept higher latency for
read-your-writes consistency.