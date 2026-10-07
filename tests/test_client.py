"""Tests for :mod:`jobradar.http.client` caching behaviour."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from jobradar.cache import Store
from jobradar.config import HttpConfig
from jobradar.http.client import BlockedError, Session
from jobradar.http.limiter import RateLimiter


def _echo_handler(request: httpx.Request) -> httpx.Response:
    payload = json.loads(request.content or b"{}")
    return httpx.Response(200, json={"params": payload.get("params", "")})


class PostBodyCacheKeyTest(unittest.TestCase):
    """Two keywords that differ only in the request body must not collide.

    The Tech in Asia source carries its query in an Algolia ``params`` body
    field, so the URL is byte-for-byte identical for every keyword. Keying the
    cache on the URL alone served keyword two the cached (empty) response of
    keyword one, and the portal reported zero jobs for every search.
    """

    def test_distinct_bodies_get_distinct_cache_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "cache.sqlite3")
            session = Session(
                domain="tia",
                http=HttpConfig(
                    base_delay=0.0, max_delay=1.0, jitter=0.0, max_retries=0, cache_ttl=600
                ),
                store=store,
                limiter=RateLimiter(),
            )
            client = httpx.AsyncClient(transport=httpx.MockTransport(_echo_handler))

            async def fake_client(_self, _proxy=None):
                return client

            async def run():
                with mock.patch.object(Session, "_client", fake_client):
                    first = await session.post(
                        "https://api.test/search", json_body={"params": "query=alpha"}
                    )
                    second = await session.post(
                        "https://api.test/search", json_body={"params": "query=beta"}
                    )
                    again = await session.post(
                        "https://api.test/search", json_body={"params": "query=alpha"}
                    )
                await client.aclose()
                return first, second, again

            try:
                first, second, again = asyncio.run(run())
            finally:
                store.close()

        self.assertEqual(first.json()["params"], "query=alpha")
        self.assertFalse(first.from_cache)
        self.assertEqual(second.json()["params"], "query=beta")
        self.assertFalse(second.from_cache)
        self.assertTrue(again.from_cache)
        self.assertEqual(again.json()["params"], "query=alpha")


def _throttle_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, headers={"Retry-After": "30"}, text="overloaded")


class CachedResponseUrlTest(unittest.TestCase):
    """A replayed response must still report the URL it stands for."""

    def test_cache_hit_keeps_the_real_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "cache.sqlite3")
            session = Session(
                domain="x",
                http=HttpConfig(base_delay=0.0, max_delay=1.0, jitter=0.0, max_retries=0, cache_ttl=600),
                store=store,
                limiter=RateLimiter(),
            )
            client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="ok")))

            async def fake_client(_self, _proxy=None):
                return client

            async def run():
                with mock.patch.object(Session, "_client", fake_client):
                    first = await session.get("https://portal.test/jobs", params={"q": "a"})
                    again = await session.get("https://portal.test/jobs", params={"q": "a"})
                await client.aclose()
                return first, again

            try:
                first, again = asyncio.run(run())
            finally:
                store.close()

        self.assertFalse(first.from_cache)
        self.assertTrue(again.from_cache)
        # Reports print this as "endpoint"; "GET https://…" is not a URL.
        self.assertEqual(again.url, "https://portal.test/jobs?q=a")
        self.assertEqual(again.url, first.url)


class ThrottleStatusTest(unittest.TestCase):
    """503 is a rate limit with a Retry-After hint, not a plain failure."""

    def test_503_honours_retry_after_and_backs_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "cache.sqlite3")
            session = Session(
                domain="x",
                http=HttpConfig(base_delay=1.0, max_delay=120.0, jitter=0.0, max_retries=0),
                store=store,
                limiter=RateLimiter(),
            )
            client = httpx.AsyncClient(transport=httpx.MockTransport(_throttle_handler))

            async def fake_client(_self, _proxy=None):
                return client

            async def run():
                with mock.patch.object(Session, "_client", fake_client):
                    with self.assertRaises(BlockedError):
                        await session.get("https://portal.test/jobs")
                await client.aclose()

            try:
                asyncio.run(run())
            finally:
                store.close()

        self.assertEqual(session.stats.throttled, 1)
        # 30s Retry-After (plus margin) instead of the 1.5x failure step.
        self.assertGreaterEqual(session.limiter.state("x").current_delay, 30.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
