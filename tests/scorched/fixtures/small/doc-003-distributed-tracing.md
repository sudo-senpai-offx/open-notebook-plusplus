# Distributed Tracing in Microservices

Distributed tracing follows a request as it crosses service boundaries.
Without tracing, a slow request in a 20-service architecture is nearly
impossible to debug.

## Span structure

A span represents one unit of work: an HTTP handler, a database query, a
cache lookup. Each span carries a trace ID (shared across all services in
the request) and a span ID (unique within the trace).

Parent-child relationships form the trace tree. The root span is the
ingress handler; child spans are downstream calls. Timing attributes on
each span reveal where latency lives.

## Sampling

Tracing every request at high volume is expensive. Sample 1% of traffic
by default, 100% of errors, and 100% of requests flagged with
`x-debug-trace: 1`. This captures the interesting cases without drowning
in data.

## Context propagation

Trace context must travel with the request: in HTTP headers
(`traceparent`, `tracestate`), in message queue attributes, and in
downstream gRPC metadata. If any hop drops the context, the trace breaks
and you see orphan spans.
