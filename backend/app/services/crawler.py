"""Run the crawler and persist its results into the relational database."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from jobradar.config import AppConfig
from jobradar.models import Job
from jobradar.pipeline import DEFAULT_ENRICH, RunResult, run_pipeline, write_json
from jobradar.report import write_csv, write_markdown, write_xlsx_report

from app.models import JobPosting, utcnow

__all__ = ["clear_postings", "execute_crawl", "persist_postings", "write_reports"]


async def execute_crawl(config: AppConfig, options: dict[str, Any]) -> RunResult:
    # A dashboard crawl leaves ``enrich`` unset when the user did not change the
    # wizard field, which means "use the platform default". Sending 0 explicitly
    # (the field set to 0) still turns the detail pass off.
    enrich = options.get("enrich")
    return await run_pipeline(
        config,
        only=options.get("sources") or None,
        radius_km=options.get("radius_km"),
        include_far=bool(options.get("include_far")),
        max_keywords=int(options.get("max_keywords") or 5),
        max_pages=options.get("max_pages"),
        allow_risky=bool(options.get("allow_risky")),
        refresh=bool(options.get("refresh")),
        min_score=float(options.get("min_score") or 0.0),
        enrich=DEFAULT_ENRICH if enrich is None else int(enrich),
    )


def write_reports(result: RunResult, out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "csv": write_csv(result, out_dir / "jobs.csv"),
        "xlsx": write_xlsx_report(result, out_dir / "jobs.xlsx"),
        "markdown": write_markdown(result, out_dir / "laporan.md", top=30),
        "json": write_json(result, out_dir / "jobs.json"),
    }
    return {key: str(value) for key, value in paths.items()}


async def clear_postings(db: AsyncSession, user_id: str) -> int:
    """Drop every stored posting for ``user_id``.

    A posting carries the score it earned against one specific profile, so when
    that profile (or the location that drives distance) changes, the stored
    rows describe a different candidate. Clearing them keeps ``/api/jobs`` from
    mixing two people's results.
    """
    result = await db.execute(delete(JobPosting).where(JobPosting.user_id == user_id))
    await db.commit()
    return int(result.rowcount or 0)


async def persist_postings(
    db: AsyncSession,
    user_id: str,
    crawl_id: str,
    jobs: list[Job],
    kept_ids: set[str] | None = None,
    profile_hash: str = "",
) -> int:
    """Upsert every scored posting, keyed so re-crawls refresh instead of double.

    ``kept_ids`` marks the postings that passed the radius/score filter; the
    rest are stored as raw results for the separate "di luar filter" section.
    ``profile_hash`` records which profile the score belongs to, so the results
    endpoint can drop rows from any other candidate.
    """
    if not jobs:
        return 0
    kept_ids = kept_ids or set()
    ids = [f"{user_id}:{job.job_id}" for job in jobs]
    rows = (
        (await db.execute(select(JobPosting).where(JobPosting.id.in_(ids))))
        .scalars()
        .all()
    )
    existing = {row.id: row for row in rows}
    now = utcnow()

    for job in jobs:
        row_id = f"{user_id}:{job.job_id}"
        row = existing.get(row_id)
        if row is None:
            row = JobPosting(
                id=row_id,
                user_id=user_id,
                job_id=job.job_id,
                first_seen=now,
            )
        row.crawl_id = crawl_id
        row.profile_hash = profile_hash
        row.source = job.source
        row.source_id = job.source_id
        row.title = job.title
        row.company = job.company
        row.url = job.url
        row.location_raw = job.location_raw
        row.area = job.area
        row.employment_type = job.employment_type
        row.salary_raw = job.salary_raw
        row.work_mode = job.work_mode
        row.distance_km = job.distance_km
        row.score = float(job.score)
        row.posted_days = job.posted_days
        row.geo_confidence = float(job.geo_confidence or 0.0)
        row.passed_filter = job.job_id in kept_ids
        row.also_on = list(job.also_on)
        row.breakdown = dict(job.breakdown)
        row.reasons = list(job.reasons)
        row.flags = list(job.flags)
        row.payload = job.to_dict()
        row.last_seen = now
        db.add(row)

    await db.commit()
    return len(jobs)
