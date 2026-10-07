"""Guards on the runtime settings."""

from __future__ import annotations

import pytest

from app.config import INSECURE_JWT_SECRET, Settings

POSTGRES = "postgresql+asyncpg://jobradar:jobradar@127.0.0.1:5433/jobradar"
STRONG_SECRET = "x" * 48


def test_public_default_secret_is_refused_on_a_server_database():
    """A known secret means anyone can forge a token for any user id."""
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(database_url=POSTGRES, jwt_secret=INSECURE_JWT_SECRET, _env_file=None)


def test_public_default_secret_is_allowed_for_local_sqlite():
    settings = Settings(
        database_url="sqlite+aiosqlite:///./data/platform.db",
        jwt_secret=INSECURE_JWT_SECRET,
        _env_file=None,
    )
    assert settings.is_sqlite


def test_an_explicit_secret_works_with_postgres():
    settings = Settings(database_url=POSTGRES, jwt_secret=STRONG_SECRET, _env_file=None)
    assert not settings.is_sqlite
    assert settings.jwt_secret == STRONG_SECRET
