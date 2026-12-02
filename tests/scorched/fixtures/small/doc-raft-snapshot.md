# Raft Snapshot

Raft snapshots compact the log by saving current state and discarding old entries. New followers receive snapshots instead of replaying the entire log. Reduces recovery time.
