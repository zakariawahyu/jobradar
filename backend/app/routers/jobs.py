"""Crawled results for the current user, read from the relational store."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import CrawlJob, JobPosting, User
from app.schemas import JobsMeta, JobsResponse

router = APIRouter(tags=["jobs"])


@router.get("/jobs", response_model=JobsResponse)
async def list_jobs(
    min_score: float = Query(0.0, ge=0.0, le=100.0),
    limit: int = Query(500, ge=1, le=2000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> JobsResponse:
    rows = (
        (
            await db.execute(
                select(JobPosting)
                .where(JobPosting.user_id == user.id, JobPosting.score >= min_score)
                .order_by(JobPosting.score.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    latest = await db.scalar(
        select(CrawlJob)
        .where(CrawlJob.user_id == user.id, CrawlJob.status == "done")
        .order_by(CrawlJob.finished_at.desc())
        .limit(1)
    )

    profile = dict(user.profile or {})
    center = dict(profile.get("center") or {})
    weights: dict[str, float] = {}
    try:
        from jobradar.config import Profile
        from jobradar.scoring import Ranker

        weights = Ranker.from_profile(Profile.from_dict(profile)).effective_weights()
    except Exception:  # noqa: BLE001 - weights are cosmetic; never fail the list
        weights = {}

    jobs = []
    for row in rows:
        payload = dict(row.payload or {})
        # Overlay the live filter flag so the UI can split kept vs raw postings.
        payload["passed_filter"] = bool(row.passed_filter)
        jobs.append(payload)

    return JobsResponse(
        meta=JobsMeta(
            profile=str(profile.get("name") or ""),
            center=str(center.get("label") or ""),
            radius_km=float(center.get("radius_km") or 0.0),
            total_jobs=len(rows),
            passed_jobs=sum(1 for row in rows if row.passed_filter),
            weights=weights,
            notes=list(latest.notes or []) if latest else [],
            crawl_id=latest.id if latest else None,
        ),
        jobs=jobs,
    )
