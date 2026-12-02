# Distributed Locking

Distributed locks coordinate access to shared resources across services. Implementations use Redis SET NX with expiry, Zookeeper ephemeral nodes, or database advisory locks. Always set an expiry to prevent deadlocks from crashed holders.
