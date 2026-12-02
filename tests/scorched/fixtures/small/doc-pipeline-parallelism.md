# Pipeline Parallelism

Pipeline parallelism splits model layers across devices; each micro-batch flows through the pipeline. Overlaps computation and communication, but bubbles (idle devices) reduce efficiency.
