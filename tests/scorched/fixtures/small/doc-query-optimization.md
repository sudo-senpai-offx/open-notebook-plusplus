# Query Optimization

The query planner chooses an execution plan based on statistics. EXPLAIN reveals the plan: index scans are fast, sequential scans are slow on large tables. Update statistics regularly so the planner has accurate data.
