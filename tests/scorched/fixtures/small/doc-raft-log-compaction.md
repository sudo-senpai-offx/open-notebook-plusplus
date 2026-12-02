# Log Compaction

Log compaction retains only the latest value for each key in a log. Kafka uses it for topic compaction; Raft uses it for snapshot recovery. Bounded log size despite infinite writes.
