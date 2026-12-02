class CircuitBreaker:
    def __init__(self, threshold: int = 5, reset_timeout: float = 30.0):
        self._threshold = threshold
        self._reset_timeout = reset_timeout
        self._failures = 0
        self._state = "closed"
        self._opened_at = None

    def call(self, func):
        if self._state == "open":
            if time.monotonic() - self._opened_at > self._reset_timeout:
                self._state = "half-open"
            else:
                raise CircuitOpenError()

        try:
            result = func()
        except Exception:
            self._failures += 1
            if self._failures >= self._threshold:
                self._state = "open"
                self._opened_at = time.monotonic()
            raise
        else:
            if self._state == "half-open":
                self._state = "closed"
                self._failures = 0
            return result