# Write-Ahead Log

A WAL records changes before applying them to the main data file. On crash, replay the WAL to recover. This is how databases achieve durability without fsync on every write.
