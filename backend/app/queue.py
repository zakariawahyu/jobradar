"""A deliberately simple crawl queue.

There is no Redis/Celery here on purpose: the queue *is* the ``crawl_jobs``
table, and a single asyncio worker task claims the oldest queued row. That is
enough to isolate per-user crawls, bound resource use to one crawl at a time,
and survive a restart (queued rows are simply picked up again).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import select, update

from app.config import Settings, get_settings
from app.db import SessionLocal
from app.models import CrawlJob, User, utcnow
from app.services.crawler import execute_crawl, persist_postings, write_reports
from app.services.profile_identity import profile_hash
from app.services.workspaces import user_config

log = logging.getLogger("jobradar.queue")


def _source_notes(result) -> list[str]:
    """One line per portal, so a 0-result crawl explains itself."""
    out: list[str] = []
    for report in getattr(result, "reports", []):
        name = report.name or report.source
        if report.ok:
            out.append(f"{name}: {report.jobs_found} lowongan ditemukan")
        else:
            detail = (report.message or "tidak ada hasil").strip().replace("\n", " ")
            out.append(f"{name}: 0 lowongan ({detail[:160]})")
    return out


async def enqueue(db, user_id: str, options: dict[str, Any]) -> CrawlJob:
    """Create a queued crawl for ``user_id`` and return it."""
    job = CrawlJob(user_id=user_id, status="queued", phase="menunggu", options=options)
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


class CrawlWorker:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is None:
            self._stop.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        self._task.cancel()
        try:
            await self._task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        self._task = None

    # ------------------------------------------------------------------
    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = await self._claim()
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                log.warning("claim gagal: %s", exc)
                job_id = None
            if job_id is None:
                await asyncio.sleep(self.settings.worker_poll_seconds)
                continue
            await self._run(job_id)

    async def _claim(self) -> str | None:
        """Atomically move the oldest queued job to ``running``."""
        async with SessionLocal() as db:
            job = (
                await db.execute(
                    select(CrawlJob)
                    .where(CrawlJob.status == "queued")
                    .order_by(CrawlJob.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if job is None:
                return None
            result = await db.execute(
                update(CrawlJob)
                .where(CrawlJob.id == job.id, CrawlJob.status == "queued")
                .values(status="running", phase="menyiapkan", started_at=utcnow())
            )
            await db.commit()
            if result.rowcount != 1:
                return None  # someone else claimed it
            return job.id

    async def _set_phase(self, job_id: str, phase: str) -> None:
        async with SessionLocal() as db:
            await db.execute(update(CrawlJob).where(CrawlJob.id == job_id).values(phase=phase))
            await db.commit()

    async def _run(self, job_id: str) -> None:
        async with SessionLocal() as db:
            job = await db.get(CrawlJob, job_id)
            if job is None:
                return
            if job.status == "cancelled":
                return
            user = await db.get(User, job.user_id)
            if user is None:
                return
            options = dict(job.options or {})
            user_id = user.id
            profile = dict(user.profile or {})
        # Fingerprint the profile we are about to rank against. Stamping it on
        # every row (and on the crawl) keeps results attributable to a specific
        # candidate even if the profile changes while this crawl is running.
        fingerprint = profile_hash(profile)

        try:
            await self._set_phase(job_id, "menyiapkan workspace")
            config, ws = user_config(user_id, profile, self.settings)
            await self._set_phase(job_id, "mengambil lowongan")
            result = await execute_crawl(config, options)
            await self._set_phase(job_id, "menyimpan hasil")
            write_reports(result, ws.out_dir)
            async with SessionLocal() as db:
                await persist_postings(
                    db,
                    user_id,
                    job_id,
                    result.all_jobs or result.jobs,
                    {job.job_id for job in result.jobs},
                    profile_hash=fingerprint,
                )
                await db.execute(
                    update(CrawlJob)
                    .where(CrawlJob.id == job_id)
                    .values(
                        status="done",
                        phase="selesai",
                        result_count=len(result.jobs),
                        notes=list(result.notes) + _source_notes(result),
                        seconds=float(result.seconds),
                        finished_at=utcnow(),
                        profile_hash=fingerprint,
                    )
                )
                await db.commit()
        except Exception as exc:  # noqa: BLE001 - surface failures to the UI
            log.exception("crawl %s gagal", job_id)
            async with SessionLocal() as db:
                await db.execute(
                    update(CrawlJob)
                    .where(CrawlJob.id == job_id)
                    .values(
                        status="error",
                        phase="gagal",
                        error=f"{type(exc).__name__}: {exc}"[:1000],
                        finished_at=utcnow(),
                    )
                )
                await db.commit()


__all__ = ["CrawlWorker", "enqueue"]
