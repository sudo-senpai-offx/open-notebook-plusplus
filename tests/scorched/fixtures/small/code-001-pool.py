from contextlib import contextmanager
from typing import Generator

class ConnectionPool:
    def __init__(self, factory, max_size: int = 10):
        self._factory = factory
        self._max_size = max_size
        self._available = []
        self._in_use = set()

    @contextmanager
    def acquire(self) -> Generator:
        conn = self._available.pop() if self._available else self._factory()
        self._in_use.add(id(conn))
        try:
            yield conn
        finally:
            self._in_use.discard(id(conn))
            self._available.append(conn)