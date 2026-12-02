#!/usr/bin/env python3
"""Generate small scorched-earth fixtures (markdown, code, HTML, JSON, CSV)."""

import os
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "small"

markdown_docs = {
    "doc-006-cqrs.md": """# Command Query Responsibility Segregation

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
read-your-writes consistency.""",

    "doc-007-event-sourcing.md": """# Event Sourcing

Event sourcing stores state changes as a sequence of immutable events,
not as the current state alone. To reconstruct state, replay the events.

## Benefits

- Audit log for free: every change is an event with a timestamp.
- Time travel: reconstruct state at any point in history.
- Debugging: replay events leading to a bug to reproduce it exactly.

## Snapshots

Replaying millions of events is slow. Periodically snapshot the current
state and only replay events after the snapshot. Snapshots can be
regenerated from the event log at any time.""",

    "doc-008-saga-pattern.md": """# Saga Pattern

A saga manages a distributed transaction across multiple services without
a two-phase commit. Each step is a local transaction; if any step fails,
compensating transactions undo the completed steps.

## Choreography vs orchestration

Choreography: each service emits events and reacts to others' events.
No central coordinator, but hard to trace the overall flow.

Orchestration: a central saga manager tells each service what to do.
Easier to observe, but the orchestrator is a single point of failure.""",

    "doc-009-observability.md": """# Observability Pillars

Observability rests on three pillars: metrics, logs, and traces.

- Metrics: numeric aggregates over time (request rate, error rate,
  latency percentiles). Cheap to store, good for alerting.
- Logs: discrete events with context. Expensive at volume, good for
  debugging a specific request.
- Traces: request flow across services. Expensive but essential for
  distributed systems.

Correlate all three with a shared request ID so an alert on a metric
leads to the relevant log and trace.""",

    "doc-010-blue-green-deployment.md": """# Blue-Green Deployment

Run two identical production environments: blue (current) and green
(next version). Route all traffic to blue. When ready, switch the router
to green. If problems appear, switch back to blue instantly.

## Requirements

- Stateless services (or backward-compatible database schema).
- A router that can switch traffic atomically.
- Health checks before and after the switch.

The switch is fast, but the rollback is equally fast — the key safety
property.""",

    "doc-011-canary-release.md": """# Canary Release

Route a small percentage of traffic to a new version while most traffic
stays on the old version. Monitor error rates and latency for the
canary cohort. If healthy, increase the rollout; if not, roll back.

## Canary analysis

Compare the canary group against the control group on the same metrics.
A regression that only appears under real load (not in staging) shows up
in the canary before it affects all users.""",

    "doc-012-feature-flags.md": """# Feature Flags

Feature flags wrap new code in a conditional so it can be turned on or
off without deploying. Decouples deployment from release.

## Types

- Release flags: hide incomplete features until they are ready.
- Operational flags: toggle expensive features during incidents.
- Permission flags: enable features for specific users or cohorts.

## Lifecycle

Remove flags after the feature is stable. A codebase full of stale flags
becomes hard to reason about.""",
}

code_files = {
    "code-001-pool.py": """from contextlib import contextmanager
from typing import Generator

class ConnectionPool:
    def __init__(self, factory, max_size: int = 10):
        self._factory = factory
        self._max_size = max_size
        self._available = []
        self._in_use = set()

    @contextmanager
    def acquire(self) -> Generator:
        conn = self._available.pop() if self._available else self._factory()
        self._in_use.add(id(conn))
        try:
            yield conn
        finally:
            self._in_use.discard(id(conn))
            self._available.append(conn)""",

    "code-002-circuit-breaker.py": """class CircuitBreaker:
    def __init__(self, threshold: int = 5, reset_timeout: float = 30.0):
        self._threshold = threshold
        self._reset_timeout = reset_timeout
        self._failures = 0
        self._state = "closed"
        self._opened_at = None

    def call(self, func):
        if self._state == "open":
            if time.monotonic() - self._opened_at > self._reset_timeout:
                self._state = "half-open"
            else:
                raise CircuitOpenError()

        try:
            result = func()
        except Exception:
            self._failures += 1
            if self._failures >= self._threshold:
                self._state = "open"
                self._opened_at = time.monotonic()
            raise
        else:
            if self._state == "half-open":
                self._state = "closed"
                self._failures = 0
            return result""",

    "code-003-rate-limiter.py": """class TokenBucket:
    def __init__(self, rate: float, capacity: int):
        self._rate = rate
        self._capacity = capacity
        self._tokens = float(capacity)
        self._last = time.monotonic()

    def allow(self) -> bool:
        now = time.monotonic()
        self._tokens = min(self._capacity,
                           self._tokens + (now - self._last) * self._rate)
        self._last = now
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False""",

    "code-004-distributed-trace.js": """function traceRequest(req, next) {
  const traceId = req.headers['traceparent'] || generateTraceId();
  const span = startSpan(traceId, req.path);
  try {
    const result = next(req);
    span.finish({ status: 'ok' });
    return result;
  } catch (err) {
    span.finish({ status: 'error', error: err.message });
    throw err;
  }
}""",

    "code-005-saga.js": """class SagaOrchestrator {
  constructor(steps) {
    this._steps = steps;
  }

  async run(input) {
    const completed = [];
    for (const step of this._steps) {
      try {
        await step.execute(input);
        completed.push(step);
      } catch (err) {
        for (const undone of completed.reverse()) {
          await undone.compensate(input);
        }
        throw err;
      }
    }
  }
}""",
}

html_docs = {
    "html-001-article.html": """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Article: Understanding GraphQL</title>
</head>
<body>
    <article>
        <header>
            <h1>Understanding GraphQL</h1>
            <p class="byline">By Jane Developer &middot; Mar 15, 2024</p>
        </header>
        <section>
            <h2>What is GraphQL?</h2>
            <p>GraphQL is a query language for APIs and a runtime for
            fulfilling those queries with your existing data. Unlike
            REST, where each endpoint returns a fixed structure, GraphQL
            lets clients request exactly the fields they need.</p>
        </section>
        <section>
            <h2>Schema</h2>
            <p>The schema defines the types and relationships in your
            data graph. It is the contract between client and server.</p>
        </section>
        <footer>
            <p>&copy; 2024 Example Publishing</p>
        </footer>
    </article>
</body>
</html>""",

    "html-002-forum.html": """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Forum: Database Connection Pooling</title>
</head>
<body>
    <h1>Forum: Database Connection Pooling</h1>
    <div class="thread">
        <div class="post">
            <strong>alice</strong> started this thread.
            <blockquote>
                <p>How do you size a connection pool for a
                Kubernetes deployment? Each pod gets its own pool.</p>
            </blockquote>
        </div>
        <hr>
        <div class="post">
            <strong>bob</strong> replied:
            <blockquote>
                <p>Start with 2 * CPU cores per pod. Monitor
                checkout wait time and adjust.</p>
            </blockquote>
        </div>
        <hr>
        <div class="post">
            <strong>carol</strong> added:
            <blockquote>
                <p>Don't forget to set max lifetime on pooled
                connections, or the database will drop stale ones.</p>
            </blockquote>
        </div>
        <hr>
        <div class="post">
            <strong>mod</strong> locked this thread.
            <p>Thanks for the discussion.</p>
        </div>
    </div>
</body>
</html>""",
}

json_docs = {
    "json-001-config.json": """{
    "service": "api-gateway",
    "version": "2.4.1",
    "endpoints": [
        {"path": "/v1/users", "method": "GET", "timeout_ms": 5000},
        {"path": "/v1/users", "method": "POST", "timeout_ms": 10000},
        {"path": "/v1/orders", "method": "GET", "timeout_ms": 3000}
    ],
    "rate_limits": {
        "default": 100,
        "burst": 200,
        "window_seconds": 60
    },
    "circuit_breaker": {
        "failure_threshold": 5,
        "reset_timeout_seconds": 30
    }
}""",

    "json-002-metadata.json": """{
    "document_id": "doc-001",
    "title": "Cloud Storage Resilience",
    "author": "Platform Team",
    "created_at": "2024-01-15T09:00:00Z",
    "tags": ["storage", "resilience", "cloud"],
    "classification": "public"
}""",

    "json-003-events.json": """{
    "trace_id": "trace-abc123",
    "spans": [
        {"span_id": "span-1", "operation": "http.handler", "duration_ms": 45},
        {"span_id": "span-2", "parent": "span-1", "operation": "db.query", "duration_ms": 12},
        {"span_id": "span-3", "parent": "span-1", "operation": "cache.lookup", "duration_ms": 2}
    ]
}""",
}

csv_docs = {
    "csv-001-metrics.csv": """timestamp,service,request_count,error_count,p95_latency_ms
2024-01-15T10:00:00Z,api-gateway,12500,12,45
2024-01-15T10:01:00Z,api-gateway,12800,8,42
2024-01-15T10:02:00Z,api-gateway,12300,15,48
2024-01-15T10:03:00Z,user-service,8900,3,28
2024-01-15T10:04:00Z,user-service,9100,2,26""",

    "csv-002-deployments.csv": """environment,version,deployed_at,status
production,v2.4.1,2024-01-15T08:00:00Z,healthy
staging,v2.5.0-rc1,2024-01-15T07:30:00Z,healthy
production,v2.4.0,2024-01-14T20:00:00Z,rolled-back""",
}

created = 0
for name, content in markdown_docs.items():
    (FIXTURES_DIR / name).write_text(content)
    created += 1
for name, content in code_files.items():
    (FIXTURES_DIR / name).write_text(content)
    created += 1
for name, content in html_docs.items():
    (FIXTURES_DIR / name).write_text(content)
    created += 1
for name, content in json_docs.items():
    (FIXTURES_DIR / name).write_text(content)
    created += 1
for name, content in csv_docs.items():
    (FIXTURES_DIR / name).write_text(content)
    created += 1

print(f"Created {created} small fixtures in {FIXTURES_DIR}")
