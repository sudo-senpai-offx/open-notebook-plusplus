# Index Selection

The query planner chooses indexes based on statistics and query shape. Composite indexes work best with equality on leading columns, range on trailing. Covering indexes avoid table lookups.
