# Database Indexing

B-tree indexes speed up point lookups and range scans but slow down writes because each index must be updated on insert. Covering indexes include all columns needed by a query, avoiding table lookups. Composite indexes work best when the leading column is the most selective.
