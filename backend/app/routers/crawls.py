"""Crawl queue endpoints: enqueue, list, inspect, cancel."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import CrawlJob, User
from app.queue import enqueue
from app.schemas import CrawlIn, CrawlOut

router = APIRouter(prefix="/crawls", tags=["crawls"])


def _crawl_out(job: CrawlJob) -> CrawlOut:
    return CrawlOut(
        id=job.id,
        status=job.status,
        phase=job.phase or "",
        result_count=job.result_count or 0,
        notes=list(job.notes or []),
        error=job.error or "",
        seconds=float(job.seconds or 0.0),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


async def _owned(db: AsyncSession, user: User, crawl_id: str) -> CrawlJob:
    job = await db.get(CrawlJob, crawl_id)
    if job is None or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Crawl tidak ditemukan")
    return job


@router.post("", response_model=CrawlOut, status_code=status.HTTP_201_CREATED)
async def create_crawl(
    payload: CrawlIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CrawlOut:
    if not user.profile:
        raise HTTPException(status_code=400, detail="Profil belum dibuat")
    options = payload.model_dump()
    job = await enqueue(db, user.id, options)
    return _crawl_out(job)


@router.get("", response_model=list[CrawlOut])
async def list_crawls(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[CrawlOut]:
    rows = (
        (
            await db.execute(
                select(CrawlJob)
                .where(CrawlJob.user_id == user.id)
                .order_by(CrawlJob.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return [_crawl_out(row) for row in rows]


@router.get("/{crawl_id}", response_model=CrawlOut)
async def get_crawl(
    crawl_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CrawlOut:
    return _crawl_out(await _owned(db, user, crawl_id))


@router.post("/{crawl_id}/cancel", response_model=CrawlOut)
async def cancel_crawl(
    crawl_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CrawlOut:
    job = await _owned(db, user, crawl_id)
    if job.status == "queued":
        job.status = "cancelled"
        job.phase = "dibatalkan"
        db.add(job)
        await db.commit()
        await db.refresh(job)
    elif job.status == "running":
        raise HTTPException(status_code=409, detail="Crawl sedang berjalan, tidak bisa dibatalkan")
    return _crawl_out(job)
