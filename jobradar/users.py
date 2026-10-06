"""Per-user accounts, sessions, and on-disk workspaces.

The dynamic dashboard needs more than one candidate: each account gets its own
profile, its own crawler cache, and its own job history. Everything here stays
inside the standard library — ``sqlite3`` for the account index and
``hashlib.pbkdf2_hmac`` for password storage — so the dashboard remains a
single ``python3 -m jobradar serve`` away from working.

Layout created per user::

    data/users.db                 account index + sessions
    data/users/<user-id>/           that user's workspace
        profile.yaml                the structured CV (editable in the wizard)
        sources.yaml                copy of the portal config, paths rewritten
        jobradar.sqlite3            HTTP cache + job history for this user
        out/jobs.json               last crawl for this user
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

DEFAULT_USERS_DB = "data/users.db"
DEFAULT_USER_DATA_DIR = "data"
SESSION_TTL_SECONDS = 30 * 24 * 3600  # 30 days
PBKDF2_ITERATIONS = 200_000
_ALGO = "pbkdf2_sha256"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    email       TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL DEFAULT '',
    password    TEXT NOT NULL,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token       TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    last_seen   REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""


# --------------------------------------------------------------------------
# Password hashing
# --------------------------------------------------------------------------
def hash_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Return an encoded pbkdf2 hash: ``algo$iterations$salt$digest``."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{_ALGO}${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time check of ``password`` against an encoded hash."""
    try:
        algo, iterations, salt_hex, digest_hex = encoded.split("$")
        if algo != _ALGO:
            return False
        expected = bytes.fromhex(digest_hex)
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


# --------------------------------------------------------------------------
# Account index
# --------------------------------------------------------------------------
class UserStore:
    """SQLite-backed accounts and sessions."""

    def __init__(self, path: str | Path = DEFAULT_USERS_DB) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "UserStore":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- accounts ------------------------------------------------------
    def create_user(self, email: str, password: str, name: str = "") -> dict[str, Any]:
        email = _normalize_email(email)
        if not email or "@" not in email:
            raise ValueError("email tidak valid")
        if len(password or "") < 6:
            raise ValueError("password minimal 6 karakter")
        user_id = uuid.uuid4().hex[:16]
        now = time.time()
        try:
            self._conn.execute(
                "INSERT INTO users (id, email, name, password, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, email, (name or "").strip(), hash_password(password), now),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("email sudah terdaftar") from exc
        return {"id": user_id, "email": email, "name": (name or "").strip(), "created_at": now}

    def verify(self, email: str, password: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE email = ?", (_normalize_email(email),)
        ).fetchone()
        if row is None or not verify_password(password or "", row["password"]):
            return None
        return _row_to_user(row)

    def get(self, user_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _row_to_user(row) if row else None

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        return int(row["n"])

    # -- sessions ------------------------------------------------------
    def create_session(self, user_id: str, ttl: int = SESSION_TTL_SECONDS) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at, last_seen)"
            " VALUES (?, ?, ?, ?, ?)",
            (token, user_id, now, now + ttl, now),
        )
        self._conn.commit()
        return token

    def session(self, token: str | None) -> dict[str, Any] | None:
        """Return the user for a live session, or ``None`` if missing/expired."""
        if not token:
            return None
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE token = ?", (token,)
        ).fetchone()
        if row is None:
            return None
        if float(row["expires_at"]) < time.time():
            self._conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            self._conn.commit()
            return None
        self._conn.execute(
            "UPDATE sessions SET last_seen = ? WHERE token = ?", (time.time(), token)
        )
        self._conn.commit()
        return self.get(str(row["user_id"]))

    def destroy_session(self, token: str | None) -> None:
        if not token:
            return
        self._conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self._conn.commit()

    def purge_expired_sessions(self) -> int:
        cursor = self._conn.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        self._conn.commit()
        return cursor.rowcount


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "email": str(row["email"]),
        "name": str(row["name"]),
        "created_at": float(row["created_at"]),
    }


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


# --------------------------------------------------------------------------
# Per-user workspace
# --------------------------------------------------------------------------
class Workspace:
    """The per-user directory: profile, portal config copy, cache, and output."""

    def __init__(self, base_dir: str | Path = DEFAULT_USER_DATA_DIR, user_id: str = "") -> None:
        self.base_dir = Path(base_dir)
        self.user_id = user_id
        self.root = self.base_dir / "users" / user_id

    # -- paths ---------------------------------------------------------
    @property
    def config_dir(self) -> Path:
        return self.root

    @property
    def profile_path(self) -> Path:
        return self.root / "profile.yaml"

    @property
    def sources_path(self) -> Path:
        return self.root / "sources.yaml"

    @property
    def cache_path(self) -> Path:
        return self.root / "jobradar.sqlite3"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def jobs_json(self) -> Path:
        return self.out_dir / "jobs.json"

    # -- lifecycle -----------------------------------------------------
    def ensure(self, base_config_dir: str | Path | None = None) -> "Workspace":
        """Create the workspace and seed it from the bundled config.

        The copied ``sources.yaml`` has its ``app.cache_path`` / ``app.output_dir``
        rewritten to this user's paths, so ``load_config`` (and therefore
        ``run`` / ``report`` / the history fallback) all resolve inside the
        user's own directory without any special-casing.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if base_config_dir is not None:
            base = Path(base_config_dir)
            if not self.profile_path.exists() and (base / "profile.yaml").exists():
                shutil.copyfile(base / "profile.yaml", self.profile_path)
            self._write_sources(base)
        return self

    def _write_sources(self, base_config_dir: Path) -> None:
        source = base_config_dir / "sources.yaml"
        if not source.exists():
            return
        with source.open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        if not isinstance(payload, dict):
            return
        # Older copies would otherwise point cache/output at the shared data
        # dir and every user would read everyone else's jobs.
        payload.setdefault("app", {})
        payload["app"]["cache_path"] = self.cache_path.as_posix()
        payload["app"]["output_dir"] = self.out_dir.as_posix()
        with self.sources_path.open("w", encoding="utf-8") as handle:
            yaml.safe_dump(payload, handle, allow_unicode=True, sort_keys=False)

    # -- profile -------------------------------------------------------
    def save_profile(self, data: dict[str, Any]) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.profile_path.open("w", encoding="utf-8") as handle:
            handle.write("# Profil kandidat — dibuat lewat dashboard JobRadar.\n")
            handle.write("# Anda bisa mengeditnya di wizard atau langsung di file ini.\n\n")
            yaml.safe_dump(data, handle, allow_unicode=True, sort_keys=False)
        return self.profile_path

    def profile_dict(self) -> dict[str, Any] | None:
        if not self.profile_path.exists():
            return None
        with self.profile_path.open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        return payload if isinstance(payload, dict) else None


__all__ = [
    "DEFAULT_USER_DATA_DIR",
    "DEFAULT_USERS_DB",
    "PBKDF2_ITERATIONS",
    "SESSION_TTL_SECONDS",
    "UserStore",
    "Workspace",
    "hash_password",
    "verify_password",
]
