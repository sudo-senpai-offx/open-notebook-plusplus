# Consistent Prefix Reads

Consistent prefix ensures readers see writes in order: if write A precedes write B, no reader sees B without A. Weaker than linear izability but cheaper to implement.
