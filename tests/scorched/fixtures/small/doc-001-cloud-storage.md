# Cloud Storage Resilience

Cloud-native applications depend on object storage for durability, but
network partitions and regional outages are inevitable. Designing for
resilience means understanding failure modes before they happen.

## Failure modes

### Silent data corruption

Bit rot can flip a single byte in a stored object. Checksums on read detect
corruption, but only if you verify them. Most cloud providers checksum at
rest, but cross-region replication introduces a window where an unchecked
copy can diverge.

### Partial write

A client crashes mid-upload. The object exists but is incomplete. Read-after-
write consistency guarantees you see your own write, but not that it is
complete. Use multipart upload with final completion confirmation.

### Region outage

An entire availability zone goes dark. Objects stored in only one zone are
unavailable until it recovers. Cross-region replication (CRR) adds latency
but survives zone loss.

## Mitigation strategy

1. Enable versioning on every bucket. Accidental deletes become recoverable.
2. Configure lifecycle rules to transition cold data to cheaper tiers.
3. Use S3 Batch Operations for large-scale integrity checks.
4. Test failover quarterly. A disaster recovery plan you have not exercised
   is fiction.
