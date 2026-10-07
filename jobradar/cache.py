"""SQLite persistence: HTTP response cache, job store, and source state.

The response cache is the single biggest anti-429 lever after rate limiting:
a re-run during development replays from disk and never touches the server.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS http_cache (
    url         TEXT PRIMARY KEY,
    status      INTEGER NOT NULL,
    body        TEXT NOT NULL,
    headers     TEXT NOT NULL DEFAULT '{}',
    fetched_at  REAL NOT NULL,
    ttl         INTEGER NOT NULL,
    hit_count   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS source_state (
    source       TEXT PRIMARY KEY,
    endpoint     TEXT NOT NULL DEFAULT '',
    item_path    TEXT NOT NULL DEFAULT '',
    selectors    TEXT NOT NULL DEFAULT '{}',
    updated_at   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id      TEXT PRIMARY KEY,
    dedupe_key  TEXT NOT NULL,
    source      TEXT NOT NULL,
    title       TEXT NOT NULL,
    company     TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    score       REAL NOT NULL DEFAULT 0,
    payload     TEXT NOT NULL,
    first_seen  REAL NOT NULL,
    last_seen   REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);
CREATE INDEX IF NOT EXISTS idx_jobs_score  ON jobs(score DESC);
"""


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- lifecycle -----------------------------------------------------
    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- http cache ----------------------------------------------------
    def get_http(self, url: str, *, max_age: int | None = None) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT status, body, headers, fetched_at, ttl FROM http_cache WHERE url = ?",
            (url,),
        ).fetchone()
        if row is None:
            return None
        age = time.time() - float(row["fetched_at"])
        effective_ttl = row["ttl"] if max_age is None else min(int(row["ttl"]), int(max_age))
        if effective_ttl >= 0 and age > effective_ttl:
            return None
        self._conn.execute(
            "UPDATE http_cache SET hit_count = hit_count + 1 WHERE url = ?", (url,)
        )
        self._conn.commit()
        return {
            "status": int(row["status"]),
            "body": row["body"],
            "headers": json.loads(row["headers"] or "{}"),
            "fetched_at": float(row["fetched_at"]),
            "age": age,
        }

    def put_http(
        self,
        url: str,
        status: int,
        body: str,
        *,
        headers: dict[str, str] | None = None,
        ttl: int = 21600,
    ) -> None:
        # Never cache a throttle/denial response: the next run must retry.
        if status in (429, 403, 401, 407, 503) and ttl > 0:
            return
        self._conn.execute(
            """
            INSERT INTO http_cache (url, status, body, headers, fetched_at, ttl, hit_count)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT(url) DO UPDATE SET
                status = excluded.status,
                body = excluded.body,
                headers = excluded.headers,
                fetched_at = excluded.fetched_at,
                ttl = excluded.ttl
            """,
            (
                url,
                int(status),
                body,
                json.dumps(headers or {}, ensure_ascii=False),
                time.time(),
                int(ttl),
            ),
        )
        self._conn.commit()

    def invalidate_http(self, url_prefix: str = "") -> int:
        cursor = self._conn.execute(
            "DELETE FROM http_cache WHERE url LIKE ?", (f"{url_prefix}%",)
        )
        self._conn.commit()
        return cursor.rowcount

    def cache_stats(self) -> dict[str, int]:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(hit_count), 0) AS hits FROM http_cache"
        ).fetchone()
        return {"cached_urls": int(row["n"]), "cache_hits": int(row["hits"])}

    # -- source state --------------------------------------------------
    def get_source_state(self, source: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT endpoint, item_path, selectors FROM source_state WHERE source = ?",
            (source,),
        ).fetchone()
        if row is None:
            return None
        return {
            "endpoint": row["endpoint"],
            "item_path": row["item_path"],
            "selectors": json.loads(row["selectors"] or "{}"),
        }

    def set_source_state(
        self,
        source: str,
        endpoint: str,
        item_path: str = "",
        selectors: dict[str, Any] | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO source_state (source, endpoint, item_path, selectors, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
                endpoint = excluded.endpoint,
                item_path = excluded.item_path,
                selectors = excluded.selectors,
                updated_at = excluded.updated_at
            """,
            (
                source,
                endpoint,
                item_path,
                json.dumps(selectors or {}, ensure_ascii=False),
                time.time(),
            ),
        )
        self._conn.commit()

    # -- jobs ----------------------------------------------------------
    def upsert_jobs(self, jobs: Iterable[Any]) -> int:
        now = time.time()
        rows = []
        for job in jobs:
            payload = json.dumps(job.to_dict(), ensure_ascii=False)
            rows.append(
                (
                    job.job_id,
                    job.dedupe_key,
                    job.source,
                    job.title,
                    job.company,
                    job.url,
                    float(job.score),
                    payload,
                )
            )
        if not rows:
            return 0
        self._conn.executemany(
            """
            INSERT INTO jobs (job_id, dedupe_key, source, title, company, url, score,
                              payload, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                score = excluded.score,
                payload = excluded.payload,
                last_seen = excluded.last_seen
            """,
            [(*row, now, now) for row in rows],
        )
        self._conn.commit()
        return len(rows)

    def all_jobs(self, min_score: float = 0.0) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT payload FROM jobs WHERE score >= ? ORDER BY score DESC",
            (min_score,),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def purge_jobs(self) -> int:
        """Delete every stored job and return how many were removed.

        Scores only mean something for the profile that produced them, so the
        dashboard empties this table when the candidate changes instead of
        letting two profiles' results pile up in the same history.
        """
        cursor = self._conn.execute("DELETE FROM jobs")
        self._conn.commit()
        return int(cursor.rowcount)

    def job_count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM jobs").fetchone()
        return int(row["n"])

    def vacuum(self) -> None:
        self._conn.execute("VACUUM")
        self._conn.commit()


__all__ = ["Store"]
