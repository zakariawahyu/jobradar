"""Auth endpoint tests."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:8]}@example.com"


async def test_register_returns_token_and_me(client: AsyncClient):
    email = _email()
    res = await client.post(
        "/api/auth/register", json={"email": email, "password": "password1", "name": "Ada"}
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == email

    me = await client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["user"]["email"] == email


async def test_duplicate_email_conflicts(client: AsyncClient):
    email = _email()
    payload = {"email": email, "password": "password1"}
    assert (await client.post("/api/auth/register", json=payload)).status_code == 201
    assert (await client.post("/api/auth/register", json=payload)).status_code == 409


async def test_login_and_bad_password(client: AsyncClient):
    email = _email()
    await client.post("/api/auth/register", json={"email": email, "password": "password1"})
    ok = await client.post("/api/auth/login", json={"email": email, "password": "password1"})
    assert ok.status_code == 200
    bad = await client.post("/api/auth/login", json={"email": email, "password": "nope"})
    assert bad.status_code == 401


async def test_me_requires_token(client: AsyncClient):
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_short_password_rejected(client: AsyncClient):
    res = await client.post("/api/auth/register", json={"email": _email(), "password": "123"})
    assert res.status_code == 422
