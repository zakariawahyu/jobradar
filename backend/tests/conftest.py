"""Shared test fixtures.

The environment is configured *before* importing the app so the cached
settings and the module-level engine point at a throwaway SQLite file and a
temporary workspace directory.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TMP = Path(tempfile.mkdtemp(prefix="jobradar-tests-"))

os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{_TMP / 'test.db'}")
os.environ.setdefault("JWT_SECRET", "test-secret-at-least-32-bytes-long-000")
os.environ.setdefault("DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("CONFIG_DIR", str(_REPO_ROOT / "config"))
os.environ.setdefault("WORKER_ENABLED", "false")

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.db import create_all, dispose  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
async def client():
    await create_all()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    await dispose()


@pytest.fixture
async def auth_client(client: AsyncClient):
    """A client already logged in as a fresh user, with its bearer header set."""
    import uuid

    email = f"user-{uuid.uuid4().hex[:8]}@example.com"
    res = await client.post(
        "/api/auth/register", json={"email": email, "password": "password1", "name": "Test"}
    )
    assert res.status_code == 201, res.text
    token = res.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture
def cv_path() -> Path:
    return _REPO_ROOT / "CV_Yunanda_Lesta_S_2026.pdf"
