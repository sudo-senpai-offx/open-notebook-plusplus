# Cron Scheduling

Cron schedules recurring tasks with minute granularity. For distributed systems, use a leader-elected cron or a distributed scheduler so the task runs exactly once. Idempotent tasks tolerate accidental double-execution.
