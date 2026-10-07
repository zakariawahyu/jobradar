"""The polite HTTP client that every source adapter talks to.

Responsibilities:
  * per-source identity (own cookie jar + rotated ``User-Agent``)
  * response caching through :class:`~jobradar.cache.Store`
  * retry with adaptive backoff driven by :class:`~jobradar.http.limiter.RateLimiter`
  * translation of hard blocks into :class:`BlockedError` instead of a hang
"""

from __future__ import annotations

import asyncio
import json as jsonlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from jobradar.cache import Store
from jobradar.config import HttpConfig, SourceConfig
from jobradar.http.limiter import CircuitOpen, RateLimiter
from jobradar.http.proxies import ProxyEntry, ProxyPool
from jobradar.http.ua import random_profile

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 524, 999}
HARD_BLOCK_STATUS = {401, 403, 407, 451}
THROTTLE_STATUS = {429, 503, 999}


class FetchError(RuntimeError):
    """Network-level failure after all retries."""


class BlockedError(RuntimeError):
    """The source refused us (or its breaker tripped). Not retryable this run."""


@dataclass
class Response:
    url: str
    status: int
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    from_cache: bool = False
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def blocked(self) -> bool:
        return self.status in (HARD_BLOCK_STATUS | THROTTLE_STATUS)

    def json(self) -> Any:
        return jsonlib.loads(self.text)


@dataclass
class SessionStats:
    requests: int = 0
    from_cache: int = 0
    throttled: int = 0
    blocked: int = 0
    errors: int = 0
    bytes: int = 0
    waited: float = 0.0

    def to_dict(self) -> dict[str, int | float]:
        return asdict(self)


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    raw = raw.strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    # HTTP-date form
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(raw)
        delta = when.timestamp() - time.time()
        return max(0.0, delta)
    except Exception:
        return None


class Session:
    """A single source's HTTP identity."""

    def __init__(
        self,
        *,
        domain: str,
        http: HttpConfig,
        store: Store,
        limiter: RateLimiter,
        ua_pool: list[str] | None = None,
        proxy_pool: ProxyPool | None = None,
        referer: str = "",
        verbose: bool = False,
    ) -> None:
        self.domain = domain
        self.http = http
        self.store = store
        self.limiter = limiter
        self.ua_pool = ua_pool or []
        self.proxy_pool = proxy_pool
        self.referer = referer
        self.verbose = verbose
        self.stats = SessionStats()
        self._profile = random_profile(self.ua_pool or None)
        self._clients: dict[str | None, httpx.AsyncClient] = {}
        self._budget = max(120.0, http.max_delay * 2.5)
        self.limiter.configure(
            domain,
            base_delay=http.base_delay,
            max_delay=http.max_delay,
            jitter=http.jitter,
            circuit_threshold=http.circuit_threshold,
            circuit_cooldown=http.circuit_cooldown,
        )

    # ------------------------------------------------------------------
    def log(self, message: str) -> None:
        if self.verbose:
            print(f"    [{self.domain}] {message}")

    def rotate_identity(self) -> None:
        """New browser identity **and** a clean cookie jar.

        Rotating the ``User-Agent`` while keeping the cookies that a bot wall
        just handed out is a half-measure: some portals fingerprint the pair.
        Clearing the jar makes the next attempt look like a fresh visitor.
        """
        self._profile = random_profile(self.ua_pool or None)
        for client in self._clients.values():
            try:
                client.cookies.clear()
            except Exception:  # noqa: BLE001 - clearing cookies is best effort
                pass
        self.log(f"rotated identity -> {self._profile.user_agent[:48]}...")

    async def _client(self, proxy: ProxyEntry | None) -> httpx.AsyncClient:
        key = proxy.url if proxy else None
        client = self._clients.get(key)
        if client is None:
            kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(self.http.timeout, connect=10.0),
                "follow_redirects": True,
                "headers": {"Accept-Encoding": "gzip, deflate"},
                "http2": False,
            }
            if proxy:
                kwargs["proxy"] = proxy.url
            client = httpx.AsyncClient(**kwargs)
            self._clients[key] = client
        return client

    # ------------------------------------------------------------------
    async def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl: int | None = None,
        refresh: bool = False,
        accept: str = "text/html,application/xhtml+xml",
    ) -> Response:
        return await self._request(
            "GET",
            url,
            params=params,
            headers=headers,
            ttl=ttl,
            refresh=refresh,
            accept=accept,
        )

    async def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl: int | None = None,
        refresh: bool = False,
        accept: str = "application/json,text/plain",
    ) -> Response:
        return await self._request(
            "POST",
            url,
            params=params,
            json_body=json_body,
            data=data,
            headers=headers,
            ttl=ttl,
            refresh=refresh,
            accept=accept,
        )

    # ------------------------------------------------------------------
    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl: int | None = None,
        refresh: bool = False,
        accept: str = "text/html",
    ) -> Response:
        from jobradar.http.ua import json_headers

        ttl = self.http.cache_ttl if ttl is None else ttl
        request_headers = dict(self._profile.as_headers(accept=accept))
        request_headers.update(json_headers(self._profile, self.referer) if "json" in accept else {})
        if headers:
            request_headers.update(headers)

        request_url = str(httpx.URL(url, params=params))
        cache_key = f"{method} {request_url}"
        # A POST source can carry everything that varies (the query, the page)
        # in its body, leaving the URL identical for every keyword. Folding the
        # body into the key keeps the second keyword from being served the
        # first keyword's cached response.
        if json_body is not None:
            cache_key += " " + jsonlib.dumps(json_body, sort_keys=True, ensure_ascii=False)
        elif data is not None:
            cache_key += " " + str(sorted(data.items()) if isinstance(data, dict) else data)
        if not refresh and ttl > 0:
            cached = self.store.get_http(cache_key, max_age=ttl)
            if cached is not None:
                self.stats.from_cache += 1
                self.log(f"cache hit {cache_key[:90]}")
                return Response(
                    # The *real* URL, not the cache key: reports print this as
                    # the endpoint that answered, so a replayed run used to show
                    # "GET https://…" as if it were a URL.
                    url=request_url,
                    status=int(cached["status"]),
                    text=cached["body"],
                    headers=cached["headers"],
                    from_cache=True,
                )

        attempt = 0
        last_error: Exception | None = None
        while attempt <= self.http.max_retries:
            attempt += 1
            proxy = self.proxy_pool.pick() if self.proxy_pool else None
            client = await self._client(proxy)

            try:
                wait_start = time.monotonic()
                await self.limiter.acquire(self.domain)
                self.stats.waited += time.monotonic() - wait_start

                response = await client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    data=data,
                    headers=request_headers,
                )
                self.stats.requests += 1
                body = response.text
                self.stats.bytes += len(body)
                status = response.status_code
                self.log(f"{status} {method} {str(response.url)[:100]} (try {attempt})")

                # Every status in ``THROTTLE_STATUS`` is a rate limit, not a
                # transport failure: 503 arrives with ``Retry-After`` from
                # overloaded portals just like 429, but used to be handled by
                # the plain-failure branch and ignored that hint.
                if status in THROTTLE_STATUS:
                    self.stats.throttled += 1
                    retry_after = (
                        _parse_retry_after(response.headers)
                        if self.http.respect_retry_after
                        else None
                    )
                    self.limiter.on_throttle(self.domain, retry_after)
                    self.rotate_identity()
                    if self.proxy_pool:
                        self.proxy_pool.report_failure(proxy)
                    last_error = BlockedError(
                        f"{self.domain}: HTTP {status} (rate limited)"
                        + (f", retry-after={retry_after:.0f}s" if retry_after else "")
                    )
                    if attempt > self.http.max_retries:
                        break
                    continue

                if status in HARD_BLOCK_STATUS:
                    self.stats.blocked += 1
                    self.limiter.on_throttle(self.domain)
                    self.rotate_identity()
                    if self.proxy_pool:
                        self.proxy_pool.report_failure(proxy, cooldown=600.0)
                    last_error = BlockedError(f"{self.domain}: HTTP {status} (blocked)")
                    if attempt > self.http.max_retries:
                        break
                    continue

                if status in RETRYABLE_STATUS:
                    self.limiter.on_failure(self.domain, status)
                    last_error = FetchError(f"{self.domain}: HTTP {status}")
                    if attempt > self.http.max_retries:
                        break
                    continue

                if self.proxy_pool:
                    self.proxy_pool.report_success(proxy)
                self.limiter.on_success(self.domain, status)

                if 200 <= status < 300 and ttl >= 0:
                    self.store.put_http(
                        cache_key, status, body, headers=dict(response.headers), ttl=ttl
                    )
                return Response(
                    url=str(response.url),
                    status=status,
                    text=body,
                    headers=dict(response.headers),
                    attempts=attempt,
                )

            except CircuitOpen as exc:
                raise BlockedError(
                    f"{self.domain}: circuit open, backing off {exc.retry_in:.0f}s"
                ) from exc
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPError) as exc:
                self.stats.errors += 1
                self.limiter.on_failure(self.domain, 0)
                if self.proxy_pool:
                    self.proxy_pool.report_failure(proxy, cooldown=120.0)
                last_error = FetchError(f"{self.domain}: {type(exc).__name__}: {exc}")
                self.log(f"transport error: {type(exc).__name__} (try {attempt})")

        if isinstance(last_error, BlockedError):
            raise last_error
        raise FetchError(str(last_error or f"{self.domain}: request failed"))

    # ------------------------------------------------------------------
    async def aclose(self) -> None:
        for client in self._clients.values():
            try:
                await client.aclose()
            except Exception:
                pass
        self._clients.clear()


class PoliteClient:
    """Factory + shared state holder for all sessions in a run."""

    def __init__(
        self,
        store: Store,
        *,
        ua_pool: list[str] | None = None,
        proxy_pool: ProxyPool | None = None,
        verbose: bool = False,
        max_wait: float = 75.0,
    ) -> None:
        self.store = store
        self.limiter = RateLimiter(max_wait=max_wait)
        self.ua_pool = ua_pool or []
        self.proxy_pool = proxy_pool
        self.verbose = verbose
        self._sessions: list[Session] = []
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    def session_for(self, source: SourceConfig) -> Session:
        session = Session(
            domain=source.id,
            http=source.http,
            store=self.store,
            limiter=self.limiter,
            ua_pool=self.ua_pool,
            proxy_pool=self.proxy_pool,
            referer=source.base_url,
            verbose=self.verbose,
        )
        self._sessions.append(session)
        return session

    def semaphore(self, source: SourceConfig) -> asyncio.Semaphore:
        return self._semaphores.setdefault(
            source.id, asyncio.Semaphore(max(1, source.http.concurrency))
        )

    def stats(self) -> dict[str, SessionStats]:
        return {s.domain: s.stats for s in self._sessions}

    async def aclose(self) -> None:
        for session in self._sessions:
            await session.aclose()
        self._sessions.clear()

    async def __aenter__(self) -> "PoliteClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()


__all__ = [
    "BlockedError",
    "FetchError",
    "PoliteClient",
    "Response",
    "Session",
    "SessionStats",
]
