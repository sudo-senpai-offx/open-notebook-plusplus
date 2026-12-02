#!/usr/bin/env python3
"""Generate ~50 more markdown fixtures to reach ~150 text-ish total."""

from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "small"

TOPICS = [
    ("abstract-syntax-tree", "Abstract Syntax Trees",
     "An AST represents source code as a tree structure. Compilers parse "
     "source into an AST, then transform and lower it to IR or machine "
     "code. AST visitors walk the tree for analysis or code generation."),
    ("actor-model", "Actor Model",
     "The actor model treats actors as primitive concurrent units. Each "
     "actor has mailbox, state, and behavior. Actors communicate via "
     "asynchronous message passing; no shared memory, no locks."),
    ("amortized-analysis", "Amortized Analysis",
     "Amortized analysis averages cost over a sequence of operations. A "
     "dynamic array doubles when full; occasional O(n) resize is amortized "
     "to O(1) per push because most pushes are cheap."),
    ("antlr-parser", "ANTLR Parser Generator",
     "ANTLR generates parsers from grammar files. It produces lexer and "
     "parser classes that walk input and build parse trees or ASTs. "
     "Supports LL(*) parsing for complex grammars."),
    ("api-gateway", "API Gateway Pattern",
     "An API gateway is a single entry point for all clients. It handles "
     "routing, authentication, rate limiting, and response aggregation. "
     "Reduces client complexity but can become a bottleneck."),
    ("backpressure", "Backpressure",
     "Backpressure signals a slow consumer to a fast producer. Reactive "
     "streams use demand signaling; TCP flow control uses window size. "
     "Without backpressure, fast producers overwhelm slow consumers."),
    ("bloom-filter", "Bloom Filter",
     "A Bloom filter is a space-efficient probabilistic set. It may "
     "return false positives but never false negatives. Use for cache "
     "filtering (avoid lookups for definitely-absent keys)."),
    ("breakpad", "Crash Reporting",
     "Breakpad captures minidumps on client crashes and uploads them for "
     "analysis. Symbol files map addresses to source locations. Essential "
     "for debugging production crashes you cannot reproduce."),
    ("cap-theorem", "CAP Theorem",
     "During a network partition, choose consistency or availability. CP "
     "rejects writes during partition; AP accepts writes and reconciles "
     "later. Partition tolerance is mandatory in distributed systems."),
    ("change-data-capture", "Change Data Capture",
     "CDC captures database changes (inserts, updates, deletes) and "
     "streams them to downstream systems. Used for cache invalidation, "
     "search indexing, and data warehouse ETL without polling."),
    ("checksum", "Checksums and Hashes",
     "Checksums detect accidental corruption (CRC32, Adler32). "
     "Cryptographic hashes (SHA-256) detect tampering. Use checksums for "
     "integrity, hashes for security."),
    ("circuit-breaker-metrics", "Circuit Breaker Metrics",
     "Monitor circuit breaker state transitions, failure rates, and "
     "half-open trial outcomes. Alert when a circuit stays open for more "
     "than 5 minutes — the dependency may be down."),
    ("command-query-separation", "Command Query Separation",
     "CQS separates methods that change state (commands) from methods "
     "that return data (queries). A command never returns a value; a "
     "query never changes state. Simplifies reasoning about side effects."),
    ("compensating-transaction", "Compensating Transaction",
     "A compensating transaction undoes a previous action when a later "
     "step fails. Unlike rollback, compensation works after the fact. "
     "Used in sagas where distributed transactions are impractical."),
    ("consistent-prefix", "Consistent Prefix Reads",
     "Consistent prefix ensures readers see writes in order: if write A "
     "precedes write B, no reader sees B without A. Weaker than linear "
     "izability but cheaper to implement."),
    ("control-plane", "Control Plane vs Data Plane",
     "The control plane manages configuration and routing decisions. The "
     "data plane forwards packets based on those decisions. Separation "
     "lets you update routing without touching forwarding."),
    ("cooperative-multitasking", "Cooperative Multitasking",
     "Tasks yield control explicitly rather than being preempted. "
     "Simpler concurrency model but a misbehaving task can block all "
     "others. Used in async/await runtimes and green threads."),
    ("cuckoo-hashing", "Cuckoo Hashing",
     "Cuckoo hashing uses two hash functions and two tables. Each key has "
     "two possible locations; insertion kicks out existing keys "
     "(cuckoo-style). Constant-time lookups, but insertion can fail and "
     "require rehashing."),
    ("deadlock-prevention", "Deadlock Prevention",
     "Deadlock occurs when two processes hold resources the other needs. "
     "Prevention: always acquire locks in the same order, use timeouts, "
     "or use lock-free data structures."),
    ("delta-encoding", "Delta Encoding",
     "Delta encoding stores differences between successive values rather "
     "than absolute values. Effective for time series where consecutive "
     "values are similar. Used in video codecs and version control."),
    ("directory-service", "Directory Service (LDAP)",
     "LDAP provides hierarchical directory lookups for users, groups, and "
     "resources. Centralized authentication and authorization. Read-heavy "
     "workloads with infrequent writes."),
    ("disjoint-set", "Disjoint Set Union",
     "DSU tracks elements partitioned into disjoint sets. Supports union "
     "and find with near-constant amortized time. Used in Kruskal's "
     "algorithm and connectivity queries."),
    ("eventual-consistency-read-repair", "Read Repair",
     "Read repair fixes inconsistent replicas during reads. When a reader "
     "detects version mismatch, it writes the newer value back to stale "
     "replicas. Eventually converges without background anti-entropy."),
    ("exponential-backoff", "Exponential Backoff with Jitter",
     "Double the wait after each failure, add random jitter to spread "
     "retries. Prevents thundering herd when a service recovers and all "
     "clients retry simultaneously."),
    ("external-sorting", "External Sorting",
     "External sort handles datasets larger than memory. Sort chunks in "
     "memory, write to disk, then merge sorted chunks. Used in databases "
     "for large ORDER BY operations."),
    ("failover", "Failover",
     "Failover switches to a standby when the primary fails. Active-"
     "passive: standby idle until needed. Active-active: both handle "
     "traffic, failover redistributes load. Health checks detect failure."),
    ("fan-in", "Fan-In Pattern",
     "Fan-in aggregates results from multiple sources into one stream. "
     "Combine with fan-out for scatter-gather: fan-out to workers, fan-in "
     "to collect results."),
    ("file-watcher", "File Watcher",
     "File watchers (inotify, kqueue, ReadDirectoryChangesW) notify when "
     "files change. Used for auto-reload, file sync, and build triggers. "
     "Can be noisy; debounce events before acting."),
    ("flow-control", "Flow Control",
     "Flow control prevents a fast sender from overwhelming a slow "
     "receiver. TCP uses sliding window; reactive streams use demand "
     "signaling; backpressure propagates pressure upstream."),
    ("foreign-function-interface", "FFI",
     "FFI lets code in one language call code in another (C from Python, "
     "Rust from C). Requires marshalling data across language boundaries. "
     "Fast but error-prone (memory ownership, type mismatches)."),
    ("fragmentation", "Memory Fragmentation",
     "External fragmentation: free memory scattered in small blocks. "
     "Internal fragmentation: allocated blocks larger than needed. "
     "Compaction and slab allocation reduce fragmentation."),
    ("garbage-collection", "Garbage Collection",
     "GC automatically reclaims unreachable memory. Stop-the-world GC "
     "pauses all threads; concurrent GC runs alongside. Tuning GC is "
     "balancing pause times vs throughput."),
    ("generational-gc", "Generational GC",
     "Generational GC divides objects by age. Young objects die quickly "
     "(minor GC, fast). Old objects survive (major GC, rare but slow). "
     "Based on the weak generational hypothesis: most objects die young."),
    ("geo-replication", "Geo-Replication",
     "Geo-replication replicates data across regions for disaster "
     "recovery and lower latency. Asynchronous replication risks data "
     "loss on failover; synchronous adds latency."),
    ("gossip-protocol", "Gossip Protocol",
     "Gossip protocols disseminate information through randomized peer-to-"
     "peer communication. Each node periodically tells random peers what "
     "it knows. Eventually consistent, highly available, no central "
     "coordinator."),
    ("graph-database", "Graph Database",
     "Graph databases store nodes and relationships. Optimized for "
     "traversal queries (friends of friends, shortest path). Property "
     "graphs (Neo4j) and RDF triplestores are common models."),
    ("halting-problem", "Halting Problem",
     "The halting problem is undecidable: no algorithm can determine "
     "whether an arbitrary program halts. Static analysis tools work "
     "around this with conservative approximations (may miss bugs, never "
     "false positives)."),
    ("hash-array-mapped-trie", "HAMT",
     "HAMT is a hash trie used in persistent data structures (Clojure "
     "maps, Scala collections). Structural sharing means updates copy "
     "only the path to the changed node, O(log n) with sharing."),
    ("heartbeat", "Heartbeat",
     "Heartbeats are periodic signals indicating liveness. Missing "
     "heartbeats trigger failure detection. Used in leader election, "
     "health checks, and failure detectors."),
    ("hierarchical-namespace", "Hierarchical Namespace",
     "Hierarchical namespaces organize resources in paths (/a/b/c). Used "
     "in file systems, DNS, and cloud storage buckets. Prefix queries "
     "efficiently list all resources under a path."),
    ("hmac", "HMAC",
     "HMAC (Hash-based Message Authentication Code) verifies message "
     "integrity and authenticity using a shared secret key. Resistant to "
     "length-extension attacks that affect plain hash-based MACs."),
    ("hollow-schema", "Hollow Schema",
     "Hollow schema deploys new code alongside old data. The new code "
     "reads old-format data and gradually migrates. Enables zero-downtime "
     "schema changes by decoupling code deploy from data migration."),
    ("hop-by-hop-authentication", "Hop-by-Hop Authentication",
     "Each network hop authenticates the previous one (mTLS between "
     "services). Different from end-to-end auth: intermediate proxies "
     "can inspect and modify traffic."),
    ("hyperloglog", "HyperLogLog",
     "HyperLogLog estimates cardinality (distinct element count) with "
     "minimal memory (~1.5 KB for 2% accuracy). Used for counting unique "
     "visitors, distinct IPs, etc."),
    ("idempotent-consumer", "Idempotent Consumer",
     "An idempotent consumer processes the same message multiple times "
     "without side effects. Deduplicate by message ID, or make operations "
     "naturally idempotent (SET instead of INCREMENT)."),
    ("immutable-data-structures", "Immutable Data Structures",
     "Immutable data structures never change after creation. Updates "
     "return new versions sharing structure with old. Enables safe "
     "sharing between threads and easy undo/redo."),
    ("index-selection", "Index Selection",
     "The query planner chooses indexes based on statistics and query "
     "shape. Composite indexes work best with equality on leading "
     "columns, range on trailing. Covering indexes avoid table lookups."),
    ("infinite-scroll", "Infinite Scroll",
     "Infinite scroll loads more content as the user scrolls. Cursor-"
     "based pagination (after/id) works better than offset for deep "
     "scrolling; offsets degrade as data grows."),
    ("inner-join", "Inner Join",
     "Inner join returns rows with matches in both tables. Hash join for "
     "large unsorted inputs, merge join for sorted, nested loop for small "
     "inputs. Indexes on join keys dramatically improve performance."),
    ("inversion-of-control", "Inversion of Control",
     "IoC delegates control flow to a framework instead of the "
     "application. Dependency injection is one form. The framework calls "
     "your code, not vice versa (Hollywood Principle)."),
    ("jit-compiler", "JIT Compiler",
     "JIT compiles bytecode to native machine code at runtime. Profiler-"
     "guided optimization hot spots. Warm-up period needed before peak "
     "performance."),
    ("journaling-filesystem", "Journaling Filesystem",
     "Journaling filesystems record changes in a journal before applying "
     "them. On crash, replay the journal to recover consistency. Faster "
     "than full filesystem check after unclean shutdown."),
    ("keystore", "Keystore",
     "A keystore stores cryptographic keys and certificates. PKCS#12, "
     "JKS (Java), PEM. Protect with strong passwords; rotate keys "
     "periodically."),
    ("lambda-architecture", "Lambda Architecture",
     "Lambda architecture runs batch and speed layers in parallel. Batch "
     "layer computes accurate results on all data; speed layer handles "
     "recent data with low latency. Serving layer merges both."),
    ("lazy-evaluation", "Lazy Evaluation",
     "Lazy evaluation delays computation until the result is needed. "
     "Haskell uses it by default. Enables infinite data structures but "
     "can cause space leaks if thunks accumulate."),
    ("leader-election", "Leader Election",
     "Leader election picks one coordinator among peers (Zookeeper, "
     "etcd, Raft). The leader serializes writes; followers replicate. "
     "On leader failure, a new election occurs."),
    ("leaky-bucket", "Leaky Bucket",
     "Leaky bucket queues requests and releases them at a fixed rate. "
     "Smooths bursty traffic but delays bursts. Contrast token bucket, "
     "which allows bursts up to capacity."),
    ("liveness-probe", "Liveness Probe",
     "A liveness probe tells Kubernetes whether a container is alive. "
     "Failed probes trigger container restart. Don't use liveness probes "
     "for readiness — they restart healthy-but-overloaded containers."),
    ("lock-striping", "Lock Striping",
     "Lock striping divides a data structure into N buckets, each with "
     "its own lock. Reduces contention compared to a single global lock. "
     "Used in ConcurrentHashMap and sharded counters."),
    ("log-structured-merge-tree", "LSM Tree",
     "LSM trees buffer writes in memory (memtable), flush to sorted "
     "files (SSTables), and compact in background. Optimized for write-"
     "heavy workloads; reads may check multiple SSTables."),
    ("maze-generation", "Maze Generation Algorithms",
     "DFS-based maze generation carves passages by backtracking. Prim's "
     "algorithm grows from a random cell. Kruskal's removes random walls "
     "that don't create cycles."),
    ("materialized-view", "Materialized View",
     "Materialized views store precomputed query results. Refresh on "
     "schedule or on demand. Faster queries at the cost of storage and "
     "stale data between refreshes."),
    ("memory-mapping", "Memory Mapping",
     "mmap maps a file into process memory. Reads/writes use normal "
     "memory access; OS handles paging. Efficient for large files and "
     "shared memory between processes."),
    ("message-queue", "Message Queue",
     "Message queues decouple producers and consumers. Producers enqueue "
     "messages; consumers dequeue and process. Buffers load spikes and "
     "enables asynchronous processing."),
    ("metcalfes-law", "Metcalfe's Law",
     "Metcalfe's Law: network value is proportional to n² (number of "
     "possible connections). Explains why networks grow exponentially "
     "more valuable as users join."),
    ("memento-pattern", "Memento Pattern",
     "Memento captures and externalizes an object's internal state "
     "without violating encapsulation. Used for undo/redo and checkpoints."),
    ("microservice-boundary", "Microservice Boundaries",
     "Service boundaries align with bounded contexts (DDD). Each service "
     "owns its data; cross-service communication via APIs or events. "
     "Boundaries that change frequently indicate wrong decomposition."),
    ("minimum-viable-product", "MVP",
     "MVP is the smallest version that delivers value and tests core "
     "assumptions. Build, measure, learn. Don't build features nobody "
     "wants."),
    ("monitoring-dashboard", "Monitoring Dashboard",
     "Dashboards visualize key metrics: error rate, latency percentiles, "
     "throughput, saturation. RED method (Rate, Errors, Duration) and USE "
     "method (Utilization, Saturation, Errors) guide dashboard design."),
    ("mutation-testing", "Mutation Testing",
     "Mutation testing introduces bugs (mutants) and checks if tests "
     "catch them. Mutation score = killed mutants / total mutants. "
     "Measures test suite effectiveness, not just coverage."),
    ("naive-consistency", "Naive Consistency",
     "Naive consistency assumes replication is instant. In distributed "
     "systems, replication takes time; readers may see stale data. Design "
     "for staleness or accept latency for consistency."),
    ("network-namespace", "Network Namespace",
     "Linux network namespaces isolate network interfaces, routes, and "
     "firewall rules. Containers use network namespaces for isolation. "
     "veth pairs connect namespaces."),
    ("non-blocking-io", "Non-Blocking I/O",
     "Non-blocking I/O returns immediately if data isn't available, "
     "rather than blocking the thread. Combined with epoll/kqueue, enables "
     "high-concurrency servers (Node.js, Netty, Go)."),
    ("object-capability", "Object-Capability Model",
     "Object-capability model: access rights are unforgeable references "
     "to objects. Possession of a reference is authority. No ambient "
     "authority; no global state."),
    ("observer-pattern", "Observer Pattern",
     "Observers subscribe to subjects and receive notifications on state "
     "change. Decouples subject from observers. Used in event systems, "
     "GUI frameworks, and reactive programming."),
    ("optimistic-ui", "Optimistic UI",
     "Optimistic UI updates the interface before the server confirms the "
     "action. If the server rejects, roll back. Makes apps feel faster "
     "but requires careful error handling."),
    ("overload-protection", "Overload Protection",
     "Overload protection rejects requests when the system is near "
     "capacity. Load shedding drops low-priority requests; concurrency "
     "limits cap in-flight requests; timeouts prevent hung requests from "
     "consuming resources."),
    ("page-cache", "Page Cache",
     "The OS page cache caches file contents in RAM. Reads hit the cache "
     "(fast); writes go to cache first, flushed to disk later. Free RAM "
     "is used for page cache, improving performance."),
    ("panic", "Panic",
     "A panic is an unrecoverable error that crashes the program (Rust, "
     "Go). Unlike exceptions, panics cannot be caught and recovered from "
     "in normal code. Use for truly unrecoverable situations."),
    ("partial-failure", "Partial Failure",
     "Distributed systems fail partially: some components fail while "
     "others work. Design for partial failure: retries, circuit breakers, "
     "timeouts, graceful degradation. Total failure is rare; partial is "
     "constant."),
    ("partitioned-table", "Partitioned Table",
     "Partitioned tables split data by key (range, hash, list). Each "
     "partition is managed independently. Improves query performance for "
     "partition-key filters and simplifies data retention (drop old "
     "partitions)."),
    ("paxos", "Paxos Consensus",
     "Paxos reaches consensus among distributed nodes despite failures. "
     "Proposers propose values; acceptors accept; learners learn the "
     "chosen value. Complex but proven correct."),
    ("peer-to-peer", "Peer-to-Peer",
     "P2P networks have no central server; peers act as both clients and "
     "servers. DHTs (Distributed Hash Tables) locate data. Resilient to "
     "node churn but harder to secure."),
    ("perfect-forward-secrecy", "Perfect Forward Secrecy",
     "PFS ensures past communications stay secret even if long-term keys "
     "are compromised. Ephemeral key exchange (ECDHE) generates session "
     "keys discarded after use."),
    ("pipeline-parallelism", "Pipeline Parallelism",
     "Pipeline parallelism splits model layers across devices; each "
     "micro-batch flows through the pipeline. Overlaps computation and "
     "communication, but bubbles (idle devices) reduce efficiency."),
    ("poison-message", "Poison Message",
     "A poison message repeatedly fails processing. Move it to a DLQ "
     "after N retries to avoid blocking the queue. Monitor DLQ depth for "
     "systemic issues."),
    ("polymorphism", "Polymorphism",
     "Polymorphism lets different types respond to the same interface. "
     "Subtype polymorphism (inheritance), parametric (generics), ad hoc "
     "(overloading). Enables code reuse and extensibility."),
    ("postmortem", "Postmortem",
     "A blameless postmortem analyzes incidents without assigning "
     "individual fault. Focus on systemic causes, contributing factors, "
     "and action items. Output: timeline, root cause, remediation."),
    ("primary-backup", "Primary-Backup Replication",
     "Primary-backup: primary handles all writes, backups replicate. On "
     "primary failure, a backup is promoted. Simple but brief unavailability "
     "during failover."),
    ("probabilistic-data-structures", "Probabilistic Data Structures",
     "Probabilistic structures (Bloom filters, HyperLogLog, Count-Min "
     "Sketch) trade accuracy for space. Used when approximate answers "
     "suffice (unique visitor counts, heavy hitter detection)."),
    ("prometheus", "Prometheus",
     "Prometheus is a time-series database and monitoring system. Pulls "
     "metrics from targets, stores in TSDB, queries with PromQL. Alerts "
     "via Alertmanager based on rules."),
    ("prototype-pattern", "Prototype Pattern",
     "Prototype creates new objects by cloning existing ones rather than "
     "instantiating from classes. Useful when object creation is expensive "
     "or types are determined at runtime."),
    ("proxy-pattern", "Proxy Pattern",
     "A proxy controls access to another object. Remote proxies (network), "
     "virtual proxies (lazy loading), protection proxies (access control). "
     "Same interface as the real object."),
    ("pubsub-versus-queue", "Pub-Sub vs Message Queue",
     "Pub-sub: one message, multiple subscribers (fan-out). Message "
     "queue: one message, one consumer (load balancing). Use pub-sub for "
     "events, queues for work distribution."),
    ("quorum", "Quorum",
     "Quorum requires a majority (N/2 + 1) of nodes to agree. Read quorum "
     "R and write quorum W with R + W > N ensures strong consistency. "
     "Trade availability for consistency."),
    ("raft-consensus", "Raft Consensus",
     "Raft is a consensus algorithm designed for understandability. "
     "Leader election, log replication, safety. Used in etcd, Consul, "
     "TiKV. Simpler than Paxos but equivalent guarantees."),
    ("rate-limiting-distributed", "Distributed Rate Limiting",
     "Distributed rate limiting shares counters across services (Redis). "
     "Centralized counter is simple but a bottleneck; sharded counters "
     "trade accuracy for scalability."),
    ("raft-log-compaction", "Log Compaction",
     "Log compaction retains only the latest value for each key in a log. "
     "Kafka uses it for topic compaction; Raft uses it for snapshot "
     "recovery. Bounded log size despite infinite writes."),
    ("rate-limiter-token-bucket", "Token Bucket Rate Limiter",
     "Token bucket adds tokens at fixed rate; each request consumes one. "
     "Empty bucket rejects requests. Allows bursts up to capacity, "
     "enforces average rate over time."),
    ("reactive-manifesto", "Reactive Manifesto",
     "Reactive systems are responsive, resilient, elastic, and message-"
     "driven. Backpressure, isolation, and location transparency enable "
     "systems that stay responsive under load."),
    ("read-replica-lag", "Read Replica Lag",
     "Replica lag is the delay between primary write and replica "
     "availability. Caused by replication throughput, network, or replica "
     "load. Monitor lag; route read-your-writes to primary."),
    ("raft-snapshot", "Raft Snapshot",
     "Raft snapshots compact the log by saving current state and "
     "discarding old entries. New followers receive snapshots instead of "
     "replaying the entire log. Reduces recovery time."),
    ("rate-limit-headers", "Rate Limit Head",
    "Rate limit headers communicate limits to clients: RateLimit-Limit, "
    "RateLimit-Remaining, RateLimit-Reset. Clients use them to back off "
    "proactively, reducing rejected requests."),
]

created = 0
for slug, title, body in TOPICS:
    fname = f"doc-{slug}.md"
    if not (FIXTURES_DIR / fname).exists():
        (FIXTURES_DIR / fname).write_text(f"# {title}\n\n{body}\n")
        created += 1

print(f"Created {created} new fixtures")
