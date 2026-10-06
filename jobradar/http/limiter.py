"""Adaptive per-domain rate limiter.

Design goals, in priority order:

1. **Never hammer.** One in-flight request per domain by default, spaced by a
   randomized delay so the traffic pattern looks like a human reading pages.
2. **React to 429 immediately.** A throttle event doubles that domain's delay
   (honouring ``Retry-After`` when larger) instead of blindly retrying.
3. **Recover automatically.** Delay decays geometrically after consecutive
   successes, so a site that only rate-limited briefly returns to base speed.
4. **Fail loudly, not fatally.** Repeated hard blocks open a circuit breaker
   for a cooldown window, so one hostile portal cannot stall the whole run.
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field


class CircuitOpen(RuntimeError):
    """Raised when a domain's breaker is open and the wait budget is blown."""

    def __init__(self, domain: str, retry_in: float) -> None:
        super().__init__(
            f"circuit open for {domain!r}; retry in {retry_in:.0f}s "
            f"(repeated throttling or hard blocks)"
        )
        self.domain = domain
        self.retry_in = retry_in


@dataclass
class DomainState:
    domain: str
    base_delay: float = 4.0
    max_delay: float = 120.0
    jitter: float = 2.0
    circuit_threshold: int = 4
    circuit_cooldown: float = 180.0
    decay: float = 0.8

    current_delay: float = 0.0
    next_allowed: float = 0.0
    requests: int = 0
    throttled: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    circuit_open_until: float = 0.0
    last_status: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def __post_init__(self) -> None:
        if self.current_delay <= 0:
            self.current_delay = self.base_delay

    @property
    def in_backoff(self) -> bool:
        return self.current_delay > self.base_delay * 1.01

    @property
    def backoff_factor(self) -> float:
        if self.base_delay <= 0:
            return 1.0
        return round(self.current_delay / self.base_delay, 2)

    def to_dict(self) -> dict[str, float | int | str]:
        return {
            "domain": self.domain,
            "requests": self.requests,
            "throttled": self.throttled,
            "failures": self.failures,
            "base_delay": round(self.base_delay, 2),
            "current_delay": round(self.current_delay, 2),
            "backoff_factor": self.backoff_factor,
            "circuit_open_until": round(self.circuit_open_until, 2),
            "last_status": self.last_status,
        }


class RateLimiter:
    """Shared across every session in a run."""

    def __init__(self, max_wait: float = 75.0, rng: random.Random | None = None) -> None:
        self._states: dict[str, DomainState] = {}
        self._rng = rng or random.Random()
        self.max_wait = max_wait

    # ------------------------------------------------------------------
    def configure(
        self,
        domain: str,
        *,
        base_delay: float,
        max_delay: float,
        jitter: float,
        circuit_threshold: int,
        circuit_cooldown: float,
    ) -> DomainState:
        state = self._states.get(domain)
        if state is None:
            state = DomainState(
                domain=domain,
                base_delay=base_delay,
                max_delay=max_delay,
                jitter=jitter,
                circuit_threshold=circuit_threshold,
                circuit_cooldown=circuit_cooldown,
            )
            self._states[domain] = state
        else:
            state.base_delay = base_delay
            state.max_delay = max_delay
            state.jitter = jitter
            state.circuit_threshold = circuit_threshold
            state.circuit_cooldown = circuit_cooldown
        return state

    def state(self, domain: str) -> DomainState:
        return self._states.setdefault(domain, DomainState(domain=domain))

    def snapshot(self) -> dict[str, dict[str, float | int | str]]:
        return {name: state.to_dict() for name, state in self._states.items()}

    def reset_circuits(self) -> None:
        for state in self._states.values():
            state.circuit_open_until = 0.0
            state.consecutive_failures = 0

    # ------------------------------------------------------------------
    async def acquire(self, domain: str) -> None:
        """Block until this domain may issue exactly one request."""
        state = self.state(domain)
        async with state.lock:
            now = time.monotonic()
            if state.circuit_open_until > now:
                remaining = state.circuit_open_until - now
                if remaining > self.max_wait:
                    raise CircuitOpen(domain, remaining)
                await asyncio.sleep(remaining)
            now = time.monotonic()
            wait = state.next_allowed - now
            if wait > 0:
                if wait > self.max_wait:
                    raise CircuitOpen(domain, wait)
                await asyncio.sleep(wait)
            # Reserve the next slot *before* releasing the lock so concurrent
            # callers cannot bunch up on the same instant.
            spacing = state.current_delay + self._rng.uniform(0.0, max(0.0, state.jitter))
            state.next_allowed = time.monotonic() + spacing
            state.requests += 1

    def on_success(self, domain: str, status: int = 200) -> None:
        state = self.state(domain)
        state.last_status = status
        state.consecutive_failures = 0
        if state.current_delay > state.base_delay:
            state.current_delay = max(state.base_delay, state.current_delay * state.decay)

    def on_throttle(self, domain: str, retry_after: float | None = None) -> None:
        state = self.state(domain)
        state.throttled += 1
        state.consecutive_failures += 1
        state.last_status = 429
        target = max(state.current_delay * 2.0, state.base_delay * 2.0)
        if retry_after and retry_after > 0:
            target = max(target, retry_after * 1.15)
        state.current_delay = min(state.max_delay, target)
        # Push the next slot out as well: the penalty applies immediately.
        state.next_allowed = max(state.next_allowed, time.monotonic() + state.current_delay)
        self._maybe_open(state)

    def on_failure(self, domain: str, status: int = 0) -> None:
        state = self.state(domain)
        state.failures += 1
        state.consecutive_failures += 1
        state.last_status = status
        state.current_delay = min(state.max_delay, state.current_delay * 1.5)
        self._maybe_open(state)

    def _maybe_open(self, state: DomainState) -> None:
        if state.consecutive_failures >= state.circuit_threshold:
            state.circuit_open_until = time.monotonic() + state.circuit_cooldown
            state.consecutive_failures = 0

    def penalize(self, domain: str, seconds: float) -> None:
        """Force a cooldown, e.g. when a proxy/IP gets flagged."""
        state = self.state(domain)
        state.circuit_open_until = max(
            state.circuit_open_until, time.monotonic() + seconds
        )


__all__ = ["CircuitOpen", "DomainState", "RateLimiter"]
