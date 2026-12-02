# Backpressure

Backpressure signals a slow consumer to a fast producer. Reactive streams use demand signaling; TCP flow control uses window size. Without backpressure, fast producers overwhelm slow consumers.
