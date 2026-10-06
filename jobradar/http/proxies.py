"""Optional rotating proxy pool.

Disabled by default. Enable only when you own and are authorised to use the
proxies: rotating residential proxies purely to evade a site's rate limits or
ToS is exactly the pattern that turns a soft 429 into a permanent ban, and may
breach the Computer Fraud provisions of the site's terms in some jurisdictions.

Health-aware so a dead proxy does not silently burn your whole run.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass, field


@dataclass
class ProxyEntry:
    url: str
    failures: int = 0
    successes: int = 0
    blocked_until: float = 0.0

    @property
    def score(self) -> float:
        return self.successes - (2.0 * self.failures)


@dataclass
class ProxyPool:
    entries: list[ProxyEntry] = field(default_factory=list)
    enabled: bool = False
    _cursor: int = 0
    _rng: random.Random = field(default_factory=random.Random, repr=False)

    @classmethod
    def from_config(cls, urls: list[str], enabled: bool) -> "ProxyPool":
        pool = cls(entries=[ProxyEntry(u) for u in urls if u.strip()], enabled=enabled)
        if enabled and not pool.entries:
            env = os.environ.get("JOBRADAR_PROXIES", "")
            pool.entries = [
                ProxyEntry(u.strip()) for u in env.split(",") if u.strip()
            ]
        return pool

    @property
    def available(self) -> bool:
        return self.enabled and bool(self.entries)

    def pick(self, now: float = 0.0) -> ProxyEntry | None:
        if not self.available:
            return None
        import time

        now = now or time.monotonic()
        live = [e for e in self.entries if e.blocked_until <= now]
        if not live:
            return None
        # Weighted pick toward healthier proxies.
        best = max(live, key=lambda e: e.score)
        weakest = min(live, key=lambda e: e.score)
        if best.score > weakest.score and self._rng.random() < 0.75:
            return best
        return self._rng.choice(live)

    def report_success(self, entry: ProxyEntry | None) -> None:
        if entry:
            entry.successes += 1

    def report_failure(self, entry: ProxyEntry | None, cooldown: float = 300.0) -> None:
        if not entry:
            return
        import time

        entry.failures += 1
        if entry.failures % 3 == 0:
            entry.blocked_until = time.monotonic() + cooldown

    def to_dict(self) -> list[dict[str, object]]:
        return [
            {
                "url": _mask(e.url),
                "successes": e.successes,
                "failures": e.failures,
                "cooldown": e.blocked_until > 0,
            }
            for e in self.entries
        ]


def _mask(url: str) -> str:
    """Hide proxy credentials in logs and reports."""
    if "@" not in url:
        return url
    scheme, _, rest = url.partition("://")
    _, _, host = rest.rpartition("@")
    return f"{scheme}://***@{host}"


__all__ = ["ProxyEntry", "ProxyPool"]
