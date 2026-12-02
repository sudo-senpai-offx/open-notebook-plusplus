# Sidecar Lifecycle

Sidecars share the application container's lifecycle: they start together and stop together. If the sidecar crashes, the application pod may restart. Use init containers for setup that must complete before the app starts.
