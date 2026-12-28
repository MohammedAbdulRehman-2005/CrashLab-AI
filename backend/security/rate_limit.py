"""Sliding-window per-client IP rate limiter and async concurrency guard.

Protects expensive acquisition, upload, extraction, verification, and regulatory
assessment endpoints with bounded memory, clean HTTP 429 + Retry-After responses,
and test-friendly reset hooks.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse

EXPENSIVE_ENDPOINT_PATHS: tuple[str, ...] = (
    "/api/registry/acquire",
    "/api/registry/upload",
    "/api/compiler/extract",
    "/api/charge-verifier/verify",
    "/api/charge-verifier/parse-intake",
    "/api/charge-verifier/export-dossier",
    "/api/regulatory/assess",
    "/api/evaluation/run-live",
)

RATE_LIMIT_EXEMPT_PATHS: frozenset[str] = frozenset({"/api/health"})


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    bucket: str


class ConcurrencyLimitExceeded(RuntimeError):
    """Raised when an expensive endpoint exceeds its concurrent execution cap."""

    def __init__(self, max_concurrent: int, retry_after_seconds: int = 2) -> None:
        super().__init__(
            f"Server concurrency limit ({max_concurrent}) reached for expensive operations. "
            "Please retry after a brief pause."
        )
        self.max_concurrent = max_concurrent
        self.retry_after_seconds = retry_after_seconds


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window per-client IP rate limiter with bounded key tracking."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        general_max_requests: int = 120,
        expensive_max_requests: int = 20,
        expensive_paths: Iterable[str] = EXPENSIVE_ENDPOINT_PATHS,
        exempt_paths: Iterable[str] = RATE_LIMIT_EXEMPT_PATHS,
        max_tracked_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if general_max_requests <= 0 or expensive_max_requests <= 0:
            raise ValueError("max_requests limits must be positive")
        self.window_seconds = float(window_seconds)
        self.general_max_requests = general_max_requests
        self.expensive_max_requests = expensive_max_requests
        self.expensive_paths = frozenset(p.rstrip("/") or "/" for p in expensive_paths)
        self.exempt_paths = frozenset(p.rstrip("/") or "/" for p in exempt_paths)
        self.max_tracked_keys = max(100, max_tracked_keys)
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def _normalize_path(self, path: str) -> str:
        return path.rstrip("/") or "/"

    def is_exempt_path(self, path: str) -> bool:
        return self._normalize_path(path) in self.exempt_paths

    def is_expensive_path(self, path: str) -> bool:
        return self._normalize_path(path) in self.expensive_paths

    def check(self, client_ip: str, path: str) -> RateLimitDecision:
        """Record a request if within quota, or return a 429 decision with Retry-After."""
        norm_path = self._normalize_path(path)
        if norm_path in self.exempt_paths:
            return RateLimitDecision(
                allowed=True,
                limit=self.general_max_requests,
                remaining=self.general_max_requests,
                retry_after_seconds=0,
                bucket="exempt",
            )

        is_expensive = norm_path in self.expensive_paths
        bucket = "expensive" if is_expensive else "general"
        limit = self.expensive_max_requests if is_expensive else self.general_max_requests
        key = (client_ip or "unknown", bucket)

        now = self._clock()
        cutoff = now - self.window_seconds

        with self._lock:
            self._evict_if_over_capacity(cutoff)
            q = self._buckets.get(key)
            if q is None:
                q = deque()
                self._buckets[key] = q

            while q and q[0] <= cutoff:
                q.popleft()

            if len(q) >= limit:
                retry_after = max(1, math.ceil(self.window_seconds - (now - q[0])))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    bucket=bucket,
                )

            q.append(now)
            remaining = max(0, limit - len(q))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_seconds=0,
                bucket=bucket,
            )

    def _evict_if_over_capacity(self, cutoff: float) -> None:
        if len(self._buckets) < self.max_tracked_keys:
            return
        stale_keys = [
            k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff
        ]
        for k in stale_keys:
            del self._buckets[k]
        # If still at capacity under high-cardinality IP flood, drop oldest keys
        while len(self._buckets) >= self.max_tracked_keys:
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]

    def reset(self) -> None:
        """Clear all rate-limit windows (useful in tests)."""
        with self._lock:
            self._buckets.clear()


class AsyncConcurrencyGuard:
    """Loop-safe async concurrency semaphore guard for expensive endpoints."""

    def __init__(
        self,
        *,
        max_concurrent: int = 4,
        wait_seconds: float = 0.0,
        retry_after_seconds: int = 2,
    ) -> None:
        if max_concurrent <= 0:
            raise ValueError("max_concurrent must be positive")
        self.max_concurrent = max_concurrent
        self.wait_seconds = max(0.0, float(wait_seconds))
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self._lock = threading.Lock()
        self._in_flight = 0

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    @property
    def available_slots(self) -> int:
        with self._lock:
            return max(0, self.max_concurrent - self._in_flight)

    def _try_acquire(self) -> bool:
        with self._lock:
            if self._in_flight >= self.max_concurrent:
                return False
            self._in_flight += 1
            return True

    def _release(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """Acquire a concurrency slot or raise ConcurrencyLimitExceeded."""
        acquired = self._try_acquire()
        if not acquired and self.wait_seconds > 0.0:
            deadline = time.monotonic() + self.wait_seconds
            while time.monotonic() < deadline:
                await asyncio.sleep(0.02)
                if self._try_acquire():
                    acquired = True
                    break

        if not acquired:
            raise ConcurrencyLimitExceeded(
                max_concurrent=self.max_concurrent,
                retry_after_seconds=self.retry_after_seconds,
            )

        try:
            yield
        finally:
            self._release()

    def reset(self) -> None:
        """Reset active slot counter (useful in tests)."""
        with self._lock:
            self._in_flight = 0


class RateLimitController:
    """Combined rate-limit + expensive-endpoint concurrency controller."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        window_seconds: int = 60,
        general_max_requests: int = 120,
        expensive_max_requests: int = 20,
        max_concurrent_expensive: int = 4,
        concurrency_wait_seconds: float = 0.0,
        trust_proxy_headers: bool = False,
        expensive_paths: Iterable[str] = EXPENSIVE_ENDPOINT_PATHS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.enabled = enabled
        self.trust_proxy_headers = trust_proxy_headers
        self.limiter = SlidingWindowRateLimiter(
            window_seconds=window_seconds,
            general_max_requests=general_max_requests,
            expensive_max_requests=expensive_max_requests,
            expensive_paths=expensive_paths,
            clock=clock,
        )
        self.concurrency = AsyncConcurrencyGuard(
            max_concurrent=max_concurrent_expensive,
            wait_seconds=concurrency_wait_seconds,
        )

    def reset(self) -> None:
        self.limiter.reset()
        self.concurrency.reset()


def extract_client_ip(request: Request, *, trust_proxy_headers: bool = False) -> str:
    """Resolve client IP without trusting spoofable headers unless behind a known proxy."""
    if trust_proxy_headers:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            first_ip = xff.split(",", 1)[0].strip()
            if first_ip:
                return first_ip
        x_real = request.headers.get("x-real-ip")
        if x_real and x_real.strip():
            return x_real.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit_exceeded_response(decision: RateLimitDecision) -> JSONResponse:
    """Build a clean HTTP 429 JSON response with Retry-After header."""
    return JSONResponse(
        status_code=429,
        content={
            "detail": (
                f"Rate limit exceeded for {decision.bucket} endpoints "
                f"(max {decision.limit} requests per window). Please retry after "
                f"{decision.retry_after_seconds} second(s)."
            ),
            "retry_after_seconds": decision.retry_after_seconds,
            "bucket": decision.bucket,
        },
        headers={
            "Retry-After": str(decision.retry_after_seconds),
            "X-RateLimit-Limit": str(decision.limit),
            "X-RateLimit-Remaining": "0",
        },
    )


def concurrency_exceeded_response(exc: ConcurrencyLimitExceeded) -> JSONResponse:
    """Build a clean HTTP 429 JSON response when expensive concurrency slots are full."""
    return JSONResponse(
        status_code=429,
        content={
            "detail": str(exc),
            "retry_after_seconds": exc.retry_after_seconds,
            "bucket": "expensive_concurrency",
        },
        headers={
            "Retry-After": str(exc.retry_after_seconds),
        },
    )
