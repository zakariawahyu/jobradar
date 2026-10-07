"""Crawl queue + results tests."""

from __future__ import annotations

import uuid

from httpx import AsyncClient

from tests.test_profile import PROFILE


async def _new_user_token(client: AsyncClient) -> dict:
    email = f"user-{uuid.uuid4().hex[:8]}@example.com"
    res = await client.post(
        "/api/auth/register", json={"email": email, "password": "password1"}
    )
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def test_preflight_ok_with_valid_profile(auth_client: AsyncClient):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    res = await auth_client.post("/api/preflight", json={"live": False})
    assert res.status_code == 200
    assert res.json()["ok"] is True


async def test_preflight_live_probe_from_async_endpoint(
    auth_client: AsyncClient, monkeypatch
):
    """The live probe must not call ``asyncio.run`` inside the request loop."""
    from unittest.mock import AsyncMock

    await auth_client.put("/api/profile", json={"profile": PROFILE})
    probes = [{"source": "kalibrr", "ok": True, "status": 200, "note": ""}]
    monkeypatch.setattr(
        "jobradar.preflight._probe_sources", AsyncMock(return_value=probes)
    )
    res = await auth_client.post("/api/preflight", json={"live": True})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["live"] == probes
    live = next(c for c in body["checks"] if c["id"] == "live")
    assert live["status"] == "ok"


async def test_enqueue_list_and_cancel(auth_client: AsyncClient):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    created = await auth_client.post("/api/crawls", json={"max_keywords": 1})
    assert created.status_code == 201, created.text
    crawl = created.json()
    assert crawl["status"] == "queued"
    assert crawl["phase"] == "menunggu"

    listed = await auth_client.get("/api/crawls")
    assert any(item["id"] == crawl["id"] for item in listed.json())

    fetched = await auth_client.get(f"/api/crawls/{crawl['id']}")
    assert fetched.status_code == 200

    cancelled = await auth_client.post(f"/api/crawls/{crawl['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled"


async def test_crawl_requires_profile(auth_client: AsyncClient):
    res = await auth_client.post("/api/crawls", json={})
    assert res.status_code == 400


async def test_crawl_accepts_enrich_and_rejects_bad_values(
    auth_client: AsyncClient, monkeypatch
):
    from app.queue import enqueue

    await auth_client.put("/api/profile", json={"profile": PROFILE})
    stored: dict = {}

    async def fake_enqueue(db, user_id, options):  # noqa: ARG001
        stored.update(options)
        return await enqueue(db, user_id, options)

    monkeypatch.setattr("app.routers.crawls.enqueue", fake_enqueue)

    ok = await auth_client.post("/api/crawls", json={"enrich": 5})
    assert ok.status_code == 201, ok.text
    assert stored["enrich"] == 5

    for bad in (-1, 101):
        res = await auth_client.post("/api/crawls", json={"enrich": bad})
        assert res.status_code == 422, res.text


async def test_crawls_are_isolated_per_user(client: AsyncClient):
    owner_headers = await _new_user_token(client)
    await client.put("/api/profile", json={"profile": PROFILE}, headers=owner_headers)
    created = await client.post("/api/crawls", json={}, headers=owner_headers)
    crawl_id = created.json()["id"]

    other_headers = await _new_user_token(client)
    assert (await client.get(f"/api/crawls/{crawl_id}", headers=other_headers)).status_code == 404
    assert (await client.get("/api/crawls", headers=other_headers)).json() == []


async def test_jobs_start_empty(auth_client: AsyncClient):
    res = await auth_client.get("/api/jobs")
    assert res.status_code == 200
    assert res.json()["meta"]["total_jobs"] == 0
