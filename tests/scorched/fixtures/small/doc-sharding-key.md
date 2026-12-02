# Choosing a Shard Key

A shard key determines which shard holds a row. Choose a key with high cardinality and even distribution. A bad shard key creates hot spots: one shard does all the work while others idle.
