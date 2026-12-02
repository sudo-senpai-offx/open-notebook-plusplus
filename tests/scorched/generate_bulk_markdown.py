#!/usr/bin/env python3
"""Bulk-generate markdown docs to reach ~100 text-ish fixtures."""

from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "small"

TOPICS = [
    ("cache-invalidation", "Cache Invalidation Strategies",
     "Cache invalidation is one of the two hard problems in computer science. "
     "Strategies include write-through, write-behind, and time-based expiry. "
     "Write-through updates cache and database simultaneously; write-behind "
     "updates cache first and database later; time-based expiry sets a TTL "
     "on each entry."),

    ("consistent-hashing", "Consistent Hashing",
     "Consistent hashing distributes keys across nodes with minimal "
     "remapping when nodes join or leave. Traditional modulo hashing "
     "remaps nearly all keys when the node count changes; consistent "
     "hashing remaps only K/N keys where K is the key count and N is the "
     "node count."),

    ("database-indexing", "Database Indexing",
     "B-tree indexes speed up point lookups and range scans but slow down "
     "writes because each index must be updated on insert. Covering indexes "
     "include all columns needed by a query, avoiding table lookups. "
     "Composite indexes work best when the leading column is the most "
     "selective."),

    ("dead-letter-queue", "Dead Letter Queue",
     "A DLQ holds messages that fail processing after N retries. It "
     "prevents poison messages from blocking the queue. Monitor DLQ depth "
     "and alert when it grows — a growing DLQ signals a systemic issue "
     "rather than isolated bad messages."),

    ("distributed-lock", "Distributed Locking",
     "Distributed locks coordinate access to shared resources across "
     "services. Implementations use Redis SET NX with expiry, Zookeeper "
     "ephemeral nodes, or database advisory locks. Always set an expiry "
     "to prevent deadlocks from crashed holders."),

    ("git-rebase", "Git Rebase vs Merge",
     "Rebase rewrites commit history onto a new base, producing a linear "
     "history. Merge preserves history with a merge commit. Rebase keeps "
     "history clean but rewrites public commits, which is dangerous on "
     "shared branches."),

    ("http-caching", "HTTP Caching",
     "HTTP caching uses headers like Cache-Control, ETag, and Last-Modified "
     "to avoid re-fetching unchanged resources. ETag validators let clients "
     "send conditional requests; the server responds 304 Not Modified if "
     "nothing changed, saving bandwidth."),

    ("load-balancing", "Load Balancing Algorithms",
     "Round-robin distributes requests equally regardless of load. "
     "Least-connections routes to the server with fewest active requests. "
     "IP hash sends the same client to the same server, useful for "
     "session affinity without sticky cookies."),

    ("migration-strategy", "Database Migration Strategy",
     "Zero-downtime migrations expand then contract: deploy code that "
     "writes to both old and new schema, backfill data, then migrate reads "
     "to the new schema, and finally drop the old. Each step is "
     "independently rollback-able."),

    ("oauth2-flows", "OAuth 2.0 Flows",
     "Authorization code flow is for server-side apps with a client "
     "secret. Implicit flow (deprecated) returned tokens directly to the "
     "browser. Client credentials flow is for service-to-service "
     "authentication without a user."),

    ("pagination-patterns", "Pagination Patterns",
     "Offset pagination (LIMIT/OFFSET) degrades as offset grows because "
     "the database scans and discards rows. Keyset pagination (WHERE id > "
     "last_id ORDER BY id LIMIT n) uses an index and stays fast regardless "
     "of depth."),

    ("read-replica", "Read Replicas",
     "Read replicas offload read traffic from the primary database. "
     "Replication lag means reads may see stale data. Route writes to the "
     "primary and reads to replicas; for read-your-writes consistency, "
     "route the user's own writes to the primary briefly."),

    ("retry-with-backoff", "Retry with Exponential Backoff",
     "Retries with fixed intervals can cause thundering herd on recovery. "
     "Exponential backoff doubles the wait after each failure, with jitter "
     "to spread retry attempts across time. Cap the maximum delay."),

    ("schema-evolution", "Schema Evolution",
     "Schema evolution changes a database schema without downtime. Additive "
     "changes (new columns, new tables) are safe. Removing columns "
     "requires a multi-step process: stop writing, backfill, then drop."),

    ("semantic-versioning", "Semantic Versioning",
     "SemVer uses MAJOR.MINOR.PATCH. MAJOR for breaking changes, MINOR for "
     "backward-compatible features, PATCH for backward-compatible bug "
     "fixes. Pre-release tags (1.0.0-alpha.1) indicate instability."),

    ("service-mesh", "Service Mesh",
     "A service mesh (e.g., Istio, Linkerd) runs a sidecar proxy alongside "
     "each service to handle mTLS, retries, timeouts, and observability. "
     "The application code stays unaware of network concerns."),

    ("sharding", "Database Sharding",
     "Sharding partitions data across multiple databases by a shard key. "
     "Cross-shard queries are expensive; design queries to hit one shard "
     "whenever possible. Resharding is a major operational event."),

    ("sidecar-pattern", "Sidecar Pattern",
     "A sidecar runs in the same pod as the application container, "
     "handling cross-cutting concerns like logging, monitoring, and service "
     "mesh proxying. The app writes to localhost; the sidecar forwards."),

    ("sse-websockets", "SSE vs WebSockets",
     "Server-Sent Events (SSE) is unidirectional (server to client) over "
     "HTTP, with automatic reconnection. WebSockets are bidirectional but "
     "more complex. Use SSE for feeds, WebSockets for chat or games."),

    ("state-machine", "State Machine Design",
     "Model business processes as state machines: order goes from pending "
     "to paid to shipped to delivered. Transitions are explicit and "
     "validated; invalid transitions are rejected, not silently ignored."),

    ("throttling", "Request Throttling",
     "Throttling delays requests rather than rejecting them, unlike rate "
     "limiting. Use throttling for smoothing traffic spikes and rate "
     "limiting for hard caps. Combine both for layered protection."),

    ("time-series-data", "Time Series Data",
     "Time series data (metrics, events) is append-only and queried by "
     "time range. Specialized databases (InfluxDB, TimescaleDB) compress "
     "older data and optimize range scans over random access."),

    ("two-phase-commit", "Two-Phase Commit",
     "2PC coordinates distributed transactions with a prepare phase (all "
     "participants vote) and a commit phase. It blocks if the coordinator "
     "fails, which is why sagas are preferred for long-running business "
     "processes."),

    ("write-ahead-log", "Write-Ahead Log",
     "A WAL records changes before applying them to the main data file. "
     "On crash, replay the WAL to recover. This is how databases achieve "
     "durability without fsync on every write."),

    ("zero-trust", "Zero Trust Networking",
     "Zero trust assumes the network is hostile and authenticates every "
     "request regardless of origin. mTLS between services, short-lived "
     "certificates, and identity-based authorization replace perimeter "
     "security."),
]

created = 0
for slug, title, body in TOPICS:
    content = f"# {title}\n\n{body}\n"
    (FIXTURES_DIR / f"doc-{slug}.md").write_text(content)
    created += 1

print(f"Created {created} additional markdown fixtures")
