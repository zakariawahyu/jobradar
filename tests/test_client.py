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
from jobradar.http.client import Session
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


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
