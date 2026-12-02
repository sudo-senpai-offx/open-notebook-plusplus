# Liveness Probe

A liveness probe tells Kubernetes whether a container is alive. Failed probes trigger container restart. Don't use liveness probes for readiness — they restart healthy-but-overloaded containers.
