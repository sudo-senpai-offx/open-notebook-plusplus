"""
Circuit breaker for AI providers.

Prevents cascading failures when a provider is repeatedly erroring out.
States: closed (normal), open (rejecting calls), half-open (testing recovery).
Thread-safe via asyncio.Lock.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from loguru import logger


class CircuitBreakerOpenError(Exception):
    """Raised when the circuit breaker is open and calls are rejected."""


@dataclass
class CircuitBreakerState:
    """Tracks the state of a single circuit breaker."""

    failure_count: int = 0
    success_count: int = 0
    last_failure_time: Optional[float] = None
    state: str = "closed"  # closed | open | half-open
    first_failure_time: Optional[float] = None


class CircuitBreaker:
    """
    Circuit breaker with configurable failure threshold and recovery timeout.

    - Closed: calls pass through. Failures increment count.
    - Open: calls rejected with CircuitBreakerOpenError. After recovery_timeout,
      transitions to half-open.
    - Half-open: first call allowed. If it succeeds, closes. If it fails, re-opens.
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        recovery_timeout_seconds: float = 60.0,
        half_open_max_calls: int = 1,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout_seconds = recovery_timeout_seconds
        self.half_open_max_calls = half_open_max_calls
        self._state = CircuitBreakerState()
        self._lock = asyncio.Lock()

    async def call(self, func: Callable, *args, **kwargs):
        """Execute `func` through the circuit breaker."""
        async with self._lock:
            allowed = await self._should_allow()
            if not allowed:
                raise CircuitBreakerOpenError(
                    f"Circuit breaker '{self.name}' is OPEN (state={self._state.state})"
                )

        try:
            result = await func(*args, **kwargs)
            await self._record_success()
            return result
        except CircuitBreakerOpenError:
            raise
        except Exception as e:
            await self._record_failure()
            raise

    async def _should_allow(self) -> bool:
        s = self._state
        now = time.monotonic()

        if s.state == "closed":
            return True

        if s.state == "open":
            # Check if recovery timeout has elapsed
            if s.last_failure_time and (
                now - s.last_failure_time
            ) >= self.recovery_timeout_seconds:
                s.state = "half-open"
                s.success_count = 0
                logger.info(f"Circuit breaker '{self.name}' -> HALF-OPEN")
                return True
            return False

        if s.state == "half-open":
            if s.success_count < self.half_open_max_calls:
                return True
            return False

        return True

    async def _record_success(self) -> None:
        s = self._state
        if s.state == "half-open":
            s.success_count += 1
            if s.success_count >= self.half_open_max_calls:
                s.state = "closed"
                s.failure_count = 0
                s.last_failure_time = None
                s.first_failure_time = None
                logger.info(f"Circuit breaker '{self.name}' -> CLOSED (recovered)")
        elif s.state == "closed":
            # Gradually decay failure count on success
            if s.failure_count > 0:
                s.failure_count = max(0, s.failure_count - 1)

    async def _record_failure(self) -> None:
        s = self._state
        now = time.monotonic()
        s.failure_count += 1
        s.last_failure_time = now
        if s.first_failure_time is None:
            s.first_failure_time = now

        if s.state == "closed" and s.failure_count >= self.failure_threshold:
            s.state = "open"
            logger.warning(
                f"Circuit breaker '{self.name}' -> OPEN "
                f"({s.failure_count} failures)"
            )
        elif s.state == "half-open":
            s.state = "open"
            logger.warning(f"Circuit breaker '{self.name}' -> OPEN (half-open failure)")

    def get_status(self) -> dict:
        return {
            "name": self.name,
            "state": self._state.state,
            "failure_count": self._state.failure_count,
            "success_count": self._state.success_count,
            "last_failure_time": self._state.last_failure_time,
            "first_failure_time": self._state.first_failure_time,
        }


# Global registry of circuit breakers per provider
_circuit_breakers: dict[str, CircuitBreaker] = {}
_circuit_breakers_lock = asyncio.Lock()


async def get_circuit_breaker(
    provider_id: str,
    failure_threshold: int = 5,
    recovery_timeout_seconds: float = 60.0,
) -> CircuitBreaker:
    """Get or create a circuit breaker for a provider."""
    async with _circuit_breakers_lock:
        if provider_id not in _circuit_breakers:
            _circuit_breakers[provider_id] = CircuitBreaker(
                name=provider_id,
                failure_threshold=failure_threshold,
                recovery_timeout_seconds=recovery_timeout_seconds,
            )
        return _circuit_breakers[provider_id]


async def get_all_circuit_breaker_statuses() -> list[dict]:
    """Return status of all circuit breakers."""
    async with _circuit_breakers_lock:
        return [cb.get_status() for cb in _circuit_breakers.values()]


async def reset_circuit_breaker(provider_id: str) -> bool:
    """Manually reset a circuit breaker to closed state."""
    async with _circuit_breakers_lock:
        cb = _circuit_breakers.get(provider_id)
        if cb is None:
            return False
        cb._state = CircuitBreakerState()
        logger.info(f"Circuit breaker '{provider_id}' manually reset to CLOSED")
        return True
