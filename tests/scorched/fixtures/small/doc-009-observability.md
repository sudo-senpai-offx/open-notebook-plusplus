# Observability Pillars

Observability rests on three pillars: metrics, logs, and traces.

- Metrics: numeric aggregates over time (request rate, error rate,
  latency percentiles). Cheap to store, good for alerting.
- Logs: discrete events with context. Expensive at volume, good for
  debugging a specific request.
- Traces: request flow across services. Expensive but essential for
  distributed systems.

Correlate all three with a shared request ID so an alert on a metric
leads to the relevant log and trace.