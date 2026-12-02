# Write Amplification

Write amplification occurs when one logical write causes multiple physical writes (index updates, WAL, compaction). It reduces SSD lifespan and slows writes. Batch writes to reduce amplification.
