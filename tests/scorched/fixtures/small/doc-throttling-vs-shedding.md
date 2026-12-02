# Throttling vs Load Shedding

Throttling delays requests; load shedding drops them when overloaded. Load shedding protects the system at the cost of some requests. Drop low-priority requests first (exports, reports), keep high-priority ones (auth, checkout).
