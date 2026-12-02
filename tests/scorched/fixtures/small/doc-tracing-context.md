# Tracing Context Propagation

Trace context (trace ID, span ID, sampling decision) propagates through HTTP headers, message headers, and gRPC metadata. Every hop must forward it; a dropped context breaks the trace.
