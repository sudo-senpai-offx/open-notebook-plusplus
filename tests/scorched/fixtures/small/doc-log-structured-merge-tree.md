# LSM Tree

LSM trees buffer writes in memory (memtable), flush to sorted files (SSTables), and compact in background. Optimized for write-heavy workloads; reads may check multiple SSTables.
