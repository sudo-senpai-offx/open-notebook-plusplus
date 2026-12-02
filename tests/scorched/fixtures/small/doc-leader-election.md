# Leader Election

Leader election picks one coordinator among peers (Zookeeper, etcd, Raft). The leader serializes writes; followers replicate. On leader failure, a new election occurs.
