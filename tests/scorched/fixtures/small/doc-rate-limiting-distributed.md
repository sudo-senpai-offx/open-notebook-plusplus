# Distributed Rate Limiting

Distributed rate limiting shares counters across services (Redis). Centralized counter is simple but a bottleneck; sharded counters trade accuracy for scalability.
