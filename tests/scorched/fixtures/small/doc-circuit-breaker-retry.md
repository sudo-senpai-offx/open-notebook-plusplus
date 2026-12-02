# Circuit Breaker and Retry Together

Combine circuit breakers with retries: retry on transient failures, open the circuit on persistent failures. Do not retry when the circuit is open — fail fast instead. Exponential backoff with jitter prevents thundering herds.
