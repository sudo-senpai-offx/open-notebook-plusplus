# Rate Limiting Strategies

Rate limiting protects backend services from being overwhelmed by client
traffic. Without it, a single misconfigured client can cause a denial of
service for all users.

## Token bucket

Tokens are added to a bucket at a fixed rate. Each request consumes one
token. If the bucket is empty, the request is rejected. Allows bursty
traffic up to the bucket size, then enforces the average rate.

## Leaky bucket

Requests are queued and released at a fixed rate. Smoother output than
token bucket, but bursts are delayed rather than rejected. Good for
smoothing traffic to a downstream service that cannot handle spikes.

## Fixed window vs sliding window

Fixed window resets the counter at fixed intervals (e.g., every minute).
Simple but allows a burst at the boundary (2x the rate in a 2-second
window straddling the reset).

Sliding window tracks each request timestamp. More accurate but requires
storing timestamps, which costs memory at high scale.

## Headers

Return `RateLimit-Limit`, `RateLimit-Remaining`, and `RateLimit-Reset`
on responses so clients can back off before hitting the limit.
