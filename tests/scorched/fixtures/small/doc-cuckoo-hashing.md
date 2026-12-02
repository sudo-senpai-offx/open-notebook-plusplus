# Cuckoo Hashing

Cuckoo hashing uses two hash functions and two tables. Each key has two possible locations; insertion kicks out existing keys (cuckoo-style). Constant-time lookups, but insertion can fail and require rehashing.
