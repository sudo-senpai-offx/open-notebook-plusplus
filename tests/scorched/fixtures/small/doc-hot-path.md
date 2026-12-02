# Hot Path Optimization

The hot path is the code executed on every request. Optimize it aggressively: avoid allocations, use efficient data structures, cache frequent lookups. Cold path (error handling, startup) can be less optimized.
