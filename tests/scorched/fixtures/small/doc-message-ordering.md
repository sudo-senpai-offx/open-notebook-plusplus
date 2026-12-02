# Message Ordering Guarantees

Message queues guarantee order within a partition or session, not globally. For global ordering, use a single partition (limits throughput) or sequence numbers at the consumer. Design for out-of-order delivery where possible.
