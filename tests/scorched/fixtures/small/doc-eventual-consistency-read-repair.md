# Read Repair

Read repair fixes inconsistent replicas during reads. When a reader detects version mismatch, it writes the newer value back to stale replicas. Eventually converges without background anti-entropy.
