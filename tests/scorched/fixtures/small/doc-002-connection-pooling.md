# Database Connection Pooling

Connection pooling reuses database connections to avoid the overhead of
establishing a new TCP connection and performing authentication on every
request. Without pooling, each request pays the full handshake cost.

## Pool sizing

Too small: requests queue, latency spikes under load. Too large: the
database exhausts file descriptors or memory, and queries contend for
locks. Start with `2 * num_cores` and adjust based on observed wait times.

## Common anti-patterns

### Borrowing without returning

If application code obtains a connection from the pool but never releases
it (forgotten `close()` or missing `finally` block), the pool slowly
drains. After exhaustion, every new request blocks indefinitely.

### Long-running transactions in the pool

A connection checked out for a long transaction holds pool capacity and
database locks. Other connections queue behind it, even for simple reads.
Keep transactions short; do not hold a pooled connection across user
think-time.

## Monitoring

Track `checkout_wait_time`, `pool_utilization`, and `active_connections`.
Alert when utilization exceeds 80% for more than 5 minutes.
