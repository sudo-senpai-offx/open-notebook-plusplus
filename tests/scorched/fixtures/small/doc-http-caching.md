# HTTP Caching

HTTP caching uses headers like Cache-Control, ETag, and Last-Modified to avoid re-fetching unchanged resources. ETag validators let clients send conditional requests; the server responds 304 Not Modified if nothing changed, saving bandwidth.
