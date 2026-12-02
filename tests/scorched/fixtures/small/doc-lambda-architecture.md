# Lambda Architecture

Lambda architecture runs batch and speed layers in parallel. Batch layer computes accurate results on all data; speed layer handles recent data with low latency. Serving layer merges both.
