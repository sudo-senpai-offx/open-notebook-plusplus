# Session Affinity

Session affinity (sticky sessions) routes a user to the same backend on every request. Simplifies in-memory session state but reduces load-balancing flexibility. Prefer stateless services with centralized session storage (Redis).
