# Lock Striping

Lock striping divides a data structure into N buckets, each with its own lock. Reduces contention compared to a single global lock. Used in ConcurrentHashMap and sharded counters.
