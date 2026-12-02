function traceRequest(req, next) {
  const traceId = req.headers['traceparent'] || generateTraceId();
  const span = startSpan(traceId, req.path);
  try {
    const result = next(req);
    span.finish({ status: 'ok' });
    return result;
  } catch (err) {
    span.finish({ status: 'error', error: err.message });
    throw err;
  }
}