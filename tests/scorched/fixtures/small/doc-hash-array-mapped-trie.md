# HAMT

HAMT is a hash trie used in persistent data structures (Clojure maps, Scala collections). Structural sharing means updates copy only the path to the changed node, O(log n) with sharing.
