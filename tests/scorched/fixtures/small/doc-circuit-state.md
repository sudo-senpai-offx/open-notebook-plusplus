# Circuit Breaker State Machine

The circuit breaker state machine has three states: closed (normal), open (failing fast), and half-open (testing recovery). Transitions are triggered by failure counts, timeouts, and trial request outcomes.
