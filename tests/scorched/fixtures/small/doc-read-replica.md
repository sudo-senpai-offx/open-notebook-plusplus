# Read Replicas

Read replicas offload read traffic from the primary database. Replication lag means reads may see stale data. Route writes to the primary and reads to replicas; for read-your-writes consistency, route the user's own writes to the primary briefly.
