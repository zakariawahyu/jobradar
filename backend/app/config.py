"""Runtime configuration for the platform backend.

Everything is driven by environment variables so the same image runs locally
(SQLite or a Docker Postgres) and in production (managed Postgres):

``DATABASE_URL``  ``postgresql+asyncpg://user:pass@host:port/db``  or
                  ``sqlite+aiosqlite:///./data/platform.db``
``JWT_SECRET``    signing key for bearer tokens
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# The crawler lives in the ``jobradar`` package at the repository root. Adding
# the root to ``sys.path`` keeps ``uvicorn --app-dir backend`` and pytest both
# able to import it without an editable install.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"), env_file_encoding="utf-8", extra="ignore"
    )

    # Database --------------------------------------------------------
    database_url: str = f"sqlite+aiosqlite:///{REPO_ROOT / 'data' / 'platform.db'}"
    db_echo: bool = False

    # Auth ------------------------------------------------------------
    jwt_secret: str = "dev-insecure-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # one week

    # Filesystem ------------------------------------------------------
    data_dir: str = str(REPO_ROOT / "data")
    config_dir: str = str(REPO_ROOT / "config")

    # Crawling --------------------------------------------------------
    worker_enabled: bool = True
    worker_poll_seconds: float = 1.0
    max_keywords_default: int = 5

    # CORS (comma separated). The Next.js BFF normally proxies same-origin,
    # but direct browser access during development needs this.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
