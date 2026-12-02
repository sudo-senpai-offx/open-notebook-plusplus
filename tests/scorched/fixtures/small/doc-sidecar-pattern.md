# Sidecar Pattern

A sidecar runs in the same pod as the application container, handling cross-cutting concerns like logging, monitoring, and service mesh proxying. The app writes to localhost; the sidecar forwards.
