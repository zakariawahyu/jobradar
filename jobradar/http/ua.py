"""Realistic browser header sets.

Rotating a plausible ``User-Agent`` together with matching ``Sec-CH-UA`` hints
and ``Accept-*`` headers avoids a large class of false-positive bot blocks.
It is *not* a substitute for respecting rate limits — it just removes the
cheapest reason a site has to reject you.
"""

from __future__ import annotations

import importlib.util
import random
from dataclasses import dataclass, field


def _accept_encoding() -> str:
    """Advertise only the encodings this interpreter can actually decode.

    httpx transparently decodes gzip/deflate, but Brotli and Zstandard need the
    optional ``brotli``/``brotlicffi``/``zstandard`` packages. Advertising ``br``
    without one of those installed makes servers reply in Brotli and httpx hand
    back the raw compressed bytes as text — every parser then sees an empty page.
    """
    encodings = ["gzip", "deflate"]
    if importlib.util.find_spec("brotli") or importlib.util.find_spec("brotlicffi"):
        encodings.append("br")
    if importlib.util.find_spec("zstandard"):
        encodings.append("zstd")
    return ", ".join(encodings)

CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
EDGE_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
FIREFOX_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
)
SAFARI_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.1 Safari/605.1.15"
)

UA_POOL: tuple[str, ...] = (
    CHROME_WIN,
    CHROME_MAC,
    CHROME_WIN,
    EDGE_WIN,
    CHROME_MAC,
    FIREFOX_WIN,
    SAFARI_MAC,
)

_UA_HINTS = {
    CHROME_WIN: ('"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"', "Windows"),
    CHROME_MAC: ('"Chromium";v="131", "Not_A Brand";v="24", "Google Chrome";v="131"', "macOS"),
    EDGE_WIN: ('"Microsoft Edge";v="131", "Chromium";v="131", "Not_A Brand";v="24"', "Windows"),
    FIREFOX_WIN: ("", "Windows"),
    SAFARI_MAC: ("", "macOS"),
}


@dataclass
class BrowserProfile:
    """A coherent set of headers for one browser identity."""

    user_agent: str
    extra: dict[str, str] = field(default_factory=dict)

    def as_headers(self, *, accept: str = "text/html,application/xhtml+xml") -> dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": f"{accept},application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": _accept_encoding(),
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "DNT": "1",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }
        headers.update(self.extra)
        return headers


def random_profile(pool: list[str] | None = None, rng: random.Random | None = None) -> BrowserProfile:
    rng = rng or random
    candidates = pool or list(UA_POOL)
    ua = rng.choice(candidates)
    platform_hint, platform_name = _UA_HINTS.get(ua, ("", "Windows"))
    extra: dict[str, str] = {}
    if platform_hint:
        extra["Sec-CH-UA"] = platform_hint
        extra["Sec-CH-UA-Mobile"] = "?0"
        extra["Sec-CH-UA-Platform"] = f'"{platform_name}"'
    if "Chrome" in ua or "Edg" in ua:
        extra["Sec-Fetch-Dest"] = "document"
        extra["Sec-Fetch-Mode"] = "navigate"
        extra["Sec-Fetch-Site"] = "none"
        extra["Sec-Fetch-User"] = "?1"
    return BrowserProfile(user_agent=ua, extra=extra)


def json_headers(profile: BrowserProfile, referer: str = "") -> dict[str, str]:
    """Header set suited to an XHR/fetch call rather than a document load."""
    headers = profile.as_headers(accept="application/json,text/plain")
    headers["Sec-Fetch-Dest"] = "empty"
    headers["Sec-Fetch-Mode"] = "cors"
    headers["Sec-Fetch-Site"] = "same-origin"
    headers["X-Requested-With"] = "XMLHttpRequest"
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = _origin(referer)
    return headers


def _origin(url: str) -> str:
    parts = url.split("/")
    if len(parts) >= 3:
        return f"{parts[0]}//{parts[2]}"
    return url


__all__ = [
    "BrowserProfile",
    "UA_POOL",
    "json_headers",
    "random_profile",
]
