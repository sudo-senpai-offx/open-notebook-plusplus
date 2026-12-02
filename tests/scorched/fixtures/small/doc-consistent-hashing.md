# Consistent Hashing

Consistent hashing distributes keys across nodes with minimal remapping when nodes join or leave. Traditional modulo hashing remaps nearly all keys when the node count changes; consistent hashing remaps only K/N keys where K is the key count and N is the node count.
