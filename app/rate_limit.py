"""Deterministic in-memory rate limits for the single-process public MVP."""

from __future__ import annotations

import ipaddress
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    retry_after: int = 0


class InMemoryRateLimiter:
    """Thread-safe sliding-window limiter; state intentionally remains process-local."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(
        self, bucket: str, client_id: str, *, limit: int, window: float = 60.0
    ) -> RateLimitDecision:
        if limit <= 0 or window <= 0:
            raise ValueError("limit and window must be positive")
        now = self._clock()
        key = (bucket, client_id)
        with self._lock:
            events = self._events[key]
            cutoff = now - window
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                retry_after = max(1, int(window - (now - events[0]) + 0.999))
                return RateLimitDecision(False, retry_after)
            events.append(now)
            return RateLimitDecision(True)


def client_identifier(
    request: Request,
    *,
    trust_proxy_headers: bool,
    trusted_proxy_hosts: tuple[str, ...],
) -> str:
    """Use a proxy-supplied address only when the direct peer is explicitly trusted."""

    peer = request.client.host if request.client is not None else "unknown"
    if not trust_proxy_headers or peer not in trusted_proxy_hosts:
        return peer
    candidate = request.headers.get("cf-connecting-ip")
    if not candidate:
        return peer
    try:
        return str(ipaddress.ip_address(candidate.strip()))
    except ValueError:
        return peer
