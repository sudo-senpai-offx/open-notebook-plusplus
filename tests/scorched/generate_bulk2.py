#!/usr/bin/env python3
"""Bulk-generate additional markdown/code fixtures to reach ~100 text-ish."""

from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "small"

TEMPLATES = [
    ("api-design", "API Design Principles",
     "Good API design follows the principle of least surprise. Resource-based "
     "URLs, standard HTTP methods, and consistent error responses make an API "
     "predictable. Version the API in the URL path (/v1/) so breaking changes "
     "do not break existing clients."),
    ("authentication", "Authentication vs Authorization",
     "Authentication verifies who a user is; authorization verifies what they "
     "are allowed to do. Authentication comes first (session, token, mTLS). "
     "Authorization checks permissions (RBAC, ABAC) after identity is "
     "established."),
    ("batch-processing", "Batch vs Stream Processing",
     "Batch processing handles finite datasets on a schedule (nightly "
     "ETL). Stream processing handles unbounded data in real time. "
     "Lambda architecture combines both; Kappa architecture uses streams "
     "for everything and derives batch from stream replay."),
    ("cache-aside", "Cache-Aside Pattern",
     "The application reads from cache, falls back to the database on miss, "
     "and writes to both. The cache is not the system of record; the "
     "database is. Handle cache misses gracefully and invalidate on write."),
    ("chaos-engineering", "Chaos Engineering",
     "Chaos engineering injects failures (kill instances, add latency, drop "
     "packets) in production to verify resilience. Start small (blast "
     "radius), observe, and expand. The goal is to find weaknesses before "
     "customers do."),
    ("circuit-breaker-retry", "Circuit Breaker and Retry Together",
     "Combine circuit breakers with retries: retry on transient failures, "
     "open the circuit on persistent failures. Do not retry when the "
     "circuit is open — fail fast instead. Exponential backoff with jitter "
     "prevents thundering herds."),
    ("client-certificates", "mTLS and Client Certificates",
     "Mutual TLS authenticates both sides of a connection. The server "
     "presents a certificate to the client; the client presents one to "
     "the server. Short-lived certificates (minutes, not years) reduce "
     "the impact of key compromise."),
    ("command-bus", "Command Bus Pattern",
     "A command bus routes commands to handlers without the caller knowing "
     "which handler executes it. Commands are immutable data objects. The "
     "bus can dispatch synchronously, asynchronously, or to a message "
     "queue."),
    ("competing-consumers", "Competing Consumers",
     "Multiple consumers read from the same queue, each processing one "
     "message at a time. Provides load balancing and redundancy. Messages "
     "are acknowledged after processing; unacknowledged messages are "
     "redelivered."),
    ("content-negotiation", "Content Negotiation",
     "HTTP content negotiation lets clients request a representation "
     "(JSON, XML, HTML) via the Accept header. The server selects the "
     "best match and responds with Content-Type. Versioning via Accept "
     "headers (application/vnd.api+json;version=1) is an alternative to "
     "URL versioning."),
    ("cron-scheduling", "Cron Scheduling",
     "Cron schedules recurring tasks with minute granularity. For "
     "distributed systems, use a leader-elected cron or a distributed "
     "scheduler so the task runs exactly once. Idempotent tasks tolerate "
     "accidental double-execution."),
    ("data-dogfooding", "Dogfooding",
     "Dogfooding means using your own product internally before releasing "
     "it. It surfaces usability issues and bugs that external testing "
     "misses. Run the production build on internal infrastructure first."),
    ("deadline-propagation", "Deadline Propagation",
     "Propagate request deadlines (context.Context, timeout headers) "
     "downstream so services stop work when the client has given up. "
     "Without deadline propagation, services waste resources on abandoned "
     "requests."),
    ("dependency-injection", "Dependency Injection",
     "Dependency injection supplies dependencies to a component rather "
     "than having the component create them. It makes unit testing easier "
     "because dependencies can be mocked. Constructor injection is the "
     "most common form."),
    ("domain-driven-design", "Domain-Driven Design",
     "DDD focuses on the core domain, using a ubiquitous language shared "
     "by developers and domain experts. Bounded contexts define explicit "
     "boundaries between subdomains, each with its own model."),
    ("eventual-consistency", "Eventual Consistency",
     "Eventual consistency guarantees that, without new updates, all "
     "replicas converge to the same state. It is weaker than strong "
     "consistency but offers higher availability. Use for use cases that "
     "tolerate temporary inconsistency (social feeds, likes)."),
    ("fail-fast", "Fail Fast",
     "Fail fast detects and reports errors immediately rather than "
     "continuing in an invalid state. A crashed process is easier to "
     "debug than one that corrupts data silently. Combine with supervision "
     "to restart crashed components."),
    ("fan-out", "Fan-Out Pattern",
     "Fan-out sends one request to multiple downstream services in "
     "parallel and aggregates responses. Use scatter-gather for scatter "
     "queries; use parallel enrichment for adding metadata to a primary "
     "request."),
    ("feature-flag-rollout", "Feature Flag Rollout",
     "Roll out feature flags to a percentage of users, then expand. "
     "Monitor error rates and business metrics at each step. Kill switches "
     "let you disable a feature instantly without deploying."),
    ("foreign-key", "Foreign Key Constraints",
     "Foreign keys enforce referential integrity at the database level. "
     "They prevent orphaned rows but add write overhead. In distributed "
     "systems, application-level validation is often preferred over "
     "cross-database foreign keys."),
    ("graceful-degradation", "Graceful Degradation",
     "Graceful degradation keeps core functionality available when "
     "non-essential dependencies fail. If the recommendation service is "
     "down, show popular items instead of personalized ones. The system "
     "stays useful at reduced capability."),
    ("headless-browser", "Headless Browser Testing",
     "Headless browsers run tests without a display server, suitable for "
     "CI. They execute JavaScript and render pages like real browsers but "
     "are slower than unit tests. Use them for critical user journeys, "
     "not every edge case."),
    ("hot-path", "Hot Path Optimization",
     "The hot path is the code executed on every request. Optimize it "
     "aggressively: avoid allocations, use efficient data structures, "
     "cache frequent lookups. Cold path (error handling, startup) can be "
     "less optimized."),
    ("idempotency-key", "Idempotency Keys",
     "Idempotency keys make retries safe. The client sends a unique key "
     "with each request; the server tracks processed keys and returns the "
     "cached response for duplicates. Essential for payment APIs."),
    ("immutable-infrastructure", "Immutable Infrastructure",
     "Immutable infrastructure replaces servers rather than patching them. "
     "Build a new image, deploy it, and destroy the old. Configuration "
     "drift is impossible because nothing is changed in place."),
    ("incident-response", "Incident Response",
     "Incident response follows detect → respond → recover → postmortem. "
     "A blameless postmortem focuses on systemic causes, not individual "
     "errors. Action items from postmortems prevent recurrence."),
    ("lazy-loading", "Lazy Loading",
     "Lazy loading defers loading related data until it is accessed. It "
     "reduces initial load time but can cause N+1 query problems if many "
     "items each trigger a separate load. Eager loading fetches related "
     "data upfront."),
    ("message-ordering", "Message Ordering Guarantees",
     "Message queues guarantee order within a partition or session, not "
     "globally. For global ordering, use a single partition (limits "
     "throughput) or sequence numbers at the consumer. Design for "
     "out-of-order delivery where possible."),
    ("monitoring-vs-observability", "Monitoring vs Observability",
     "Monitoring tells you something is wrong (alert on high error rate). "
     "Observability tells you why (trace the request through services). "
     "Monitoring needs predefined dashboards; observability needs "
     "high-cardinality data for ad-hoc investigation."),
    ("mutual-exclusion", "Mutual Exclusion",
     "Mutual exclusion ensures only one process accesses a resource at a "
     "time. Distributed mutexes (Redlock, Zookeeper) coordinate across "
     "machines. Always use timeouts to avoid indefinite blocking."),
    ("observability-instrumentation", "Observability Instrumentation",
     "Instrument code with traces, metrics, and logs at library boundaries "
     "rather than business logic. Auto-instrumentation (agents) captures "
     "framework code; manual instrumentation captures business context."),
    ("optimistic-locking", "Optimistic Locking",
     "Optimistic locking uses version numbers to detect concurrent writes. "
     "Read a row with version 5, update with WHERE version = 5. If another "
     "transaction updated it first, the WHERE clause matches zero rows "
     "and the update fails; retry with fresh data."),
    ("pagination-cursor", "Cursor-Based Pagination",
     "Cursor pagination returns an opaque token with each page; the client "
     "passes it back to get the next page. More stable than offset "
     "pagination when items are inserted or deleted between pages."),
    ("partition-tolerance", "Partition Tolerance",
     "The CAP theorem: during a network partition, choose consistency or "
     "availability. CP systems reject writes during a partition; AP "
     "systems accept writes and reconcile later. Most distributed systems "
     "are AP with eventual consistency."),
    ("pointer-arithmetic", "Pointer Arithmetic",
     "Pointer arithmetic lets you traverse memory by adding offsets to "
     "pointers. It is fast but error-prone (buffer overflows, use-after-"
     "free). Modern languages avoid it in favor of references and slices."),
    ("polling-vs-webhooks", "Polling vs Webhooks",
     "Polling asks the server for updates repeatedly (simple but "
     "inefficient). Webhooks let the server push updates to the client "
     "(efficient but requires a public endpoint). Use polling for "
     "infrequent checks, webhooks for real-time."),
    ("process-supervision", "Process Supervision",
     "A supervisor restarts child processes when they crash. Erlang/OTP "
     "popularized this model: let processes fail, isolate failures, and "
     "restart to a known-good state. Supervision trees form hierarchies."),
    ("provenance-tracking", "Data Provenance",
     "Provenance tracks the origin and transformations of data. It answers "
     "where a value came from and how it was derived. Essential for "
     "auditing and debugging data pipelines."),
    ("pub-sub", "Publish-Subscribe",
     "Pub-sub decouples publishers from subscribers. Publishers emit "
     "events to a topic; subscribers receive events they care about. "
     "Subscribers can come and go without affecting publishers."),
    ("query-optimization", "Query Optimization",
     "The query planner chooses an execution plan based on statistics. "
     "EXPLAIN reveals the plan: index scans are fast, sequential scans "
     "are slow on large tables. Update statistics regularly so the planner "
     "has accurate data."),
    ("rate-limit-algorithm", "Rate Limiting Algorithms",
     "Token bucket allows bursts up to bucket capacity; leaky bucket "
     "smooths output at a fixed rate; fixed window is simple but allows "
     "boundary bursts; sliding window is accurate but memory-intensive. "
     "Choose based on traffic pattern."),
    ("read-committed", "Read Committed Isolation",
     "Read committed isolation (default in most databases) prevents dirty "
     "reads but allows non-repeatable reads and phantom reads. Serializable "
     "isolation prevents all anomalies but costs performance."),
    ("reactive-streams", "Reactive Streams",
     "Reactive streams handle asynchronous data streams with backpressure: "
     "the subscriber signals how many items it can handle. Prevents fast "
     "producers from overwhelming slow consumers."),
    ("rollback-strategy", "Rollback Strategy",
     "A rollback returns the system to the last known-good state. Database "
     "rollbacks use transactions; application rollbacks deploy the "
     "previous version. Test rollbacks regularly — an untested rollback "
     "is a second incident."),
    ("circuit-state", "Circuit Breaker State Machine",
     "The circuit breaker state machine has three states: closed (normal), "
     "open (failing fast), and half-open (testing recovery). Transitions "
     "are triggered by failure counts, timeouts, and trial request "
     "outcomes."),
    ("service-discovery", "Service Discovery",
     "Service discovery lets services find each other without hardcoded "
     "addresses. Client-side discovery: the client queries a registry. "
     "Server-side discovery: a load balancer queries the registry."),
    ("session-affinity", "Session Affinity",
     "Session affinity (sticky sessions) routes a user to the same backend "
     "on every request. Simplifies in-memory session state but reduces "
     "load-balancing flexibility. Prefer stateless services with "
     "centralized session storage (Redis)."),
    ("sharding-key", "Choosing a Shard Key",
     "A shard key determines which shard holds a row. Choose a key with "
     "high cardinality and even distribution. A bad shard key creates hot "
     "spots: one shard does all the work while others idle."),
    ("sidecar-lifecycle", "Sidecar Lifecycle",
     "Sidecars share the application container's lifecycle: they start "
     "together and stop together. If the sidecar crashes, the application "
     "pod may restart. Use init containers for setup that must complete "
     "before the app starts."),
    ("slo-vs-sla", "SLO vs SLA",
     "An SLO (Service Level Objective) is an internal target (99.9% "
     "availability). An SLA (Service Level Agreement) is a customer-facing "
     "commitment with penalties. Set SLOs stricter than SLAs for safety "
     "margin."),
    ("source-control", "Source Control Best Practices",
     "Commit early and often; each commit should be a single logical "
     "change. Write descriptive commit messages. Use feature branches for "
     "isolation and code review before merging to main."),
    ("stream-processing", "Stream Processing Concepts",
     "Stream processing operates on unbounded data with windowing "
     "(tumbling, sliding, session windows). State management and "
     "exactly-once semantics are the hard parts."),
    ("templating", "Templating Engines",
     "Templating engines generate text (HTML, SQL, config) from templates "
     "and data. Logic-less templates (Mustache) separate presentation from "
     "logic; full-featured templates (Jinja2) allow logic in templates."),
    ("throttling-vs-shedding", "Throttling vs Load Shedding",
     "Throttling delays requests; load shedding drops them when overloaded. "
     "Load shedding protects the system at the cost of some requests. "
     "Drop low-priority requests first (exports, reports), keep "
     "high-priority ones (auth, checkout)."),
    ("timeouts", "Timeouts Everywhere",
     "Every network call needs a timeout. Without one, a hung downstream "
     "service holds threads and connections until they exhaust. Set "
     "timeouts based on SLOs, not guesses."),
    ("tracing-context", "Tracing Context Propagation",
     "Trace context (trace ID, span ID, sampling decision) propagates "
     "through HTTP headers, message headers, and gRPC metadata. Every hop "
     "must forward it; a dropped context breaks the trace."),
    ("transaction-outbox", "Transaction Outbox Pattern",
     "The outbox pattern writes events to a table in the same database "
     "transaction as business data. A separate process reads the outbox "
     "and publishes events. Guarantees atomicity without distributed "
     "transactions."),
    ("vertical-scaling", "Vertical Scaling Limits",
     "Vertical scaling adds resources to a single server (CPU, RAM). It "
     "is simpler than horizontal scaling but hits a hard ceiling and "
     "creates a single point of failure. Horizontal scaling scales out "
     "instead of up."),
    ("webhook-retries", "Webhook Retry Logic",
     "Webhook deliveries can fail (receiver down, network). Retry with "
     "exponential backoff and a maximum attempt count. Log failed "
     "deliveries for manual retry. Idempotent receivers tolerate "
     "duplicate deliveries."),
    ("write-amplification", "Write Amplification",
     "Write amplification occurs when one logical write causes multiple "
     "physical writes (index updates, WAL, compaction). It reduces SSD "
     "lifespan and slows writes. Batch writes to reduce amplification."),
    ("xss-prevention", "XSS Prevention",
     "Cross-site scripting injects malicious scripts into web pages. "
     "Prevent by escaping output, using Content Security Policy, and "
     "never inserting raw user input into HTML. Context-aware escaping "
     "(HTML, JavaScript, CSS, URL) is essential."),
    ("zero-downtime-migration", "Zero-Downtime Schema Migration",
     "Run migrations in phases: add new columns (backward compatible), "
     "backfill data, switch reads/writes, remove old columns. Each phase "
     "is independently deployable and rollback-able."),
]

created = 0
for slug, title, body in TEMPLATES:
    fname = f"doc-{slug}.md"
    if not (FIXTURES_DIR / fname).exists():
        (FIXTURES_DIR / fname).write_text(f"# {title}\n\n{body}\n")
        created += 1

print(f"Created {created} new fixtures (skipped existing)")
