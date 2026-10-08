"""Relational schema for the platform.

Three tables carry everything the platform needs:

``users``         account + the structured profile (a CV) as JSON
``crawl_jobs``    the simple, database-backed crawl queue and its history
``job_postings``  every crawled posting, de-duplicated per user

Transient things (HTTP response cache, per-crawl report files) stay in each
user's workspace directory, because they are scratch/derived data and do not
belong in the shared relational store.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    crawls: Mapped[list["CrawlJob"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class CrawlJob(Base):
    __tablename__ = "crawl_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # queued | running | done | error | cancelled
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    phase: Mapped[str] = mapped_column(String(80), default="")
    # Fingerprint of the profile this crawl ran against, so results stay
    # attributable to a candidate instead of blending across profiles.
    profile_hash: Mapped[str] = mapped_column(String(64), default="")
    options: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="crawls")


class JobPosting(Base):
    __tablename__ = "job_postings"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_job_per_user"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    crawl_id: Mapped[str] = mapped_column(String(32), index=True)
    job_id: Mapped[str] = mapped_column(String(40), index=True)
    # Fingerprint of the profile this row was scored against. ``/api/jobs``
    # only ever returns rows matching the user's *current* profile, so a row
    # from an earlier candidate can never leak into the list.
    profile_hash: Mapped[str] = mapped_column(String(64), default="", index=True)

    # Free-text fields come straight from job boards and are occasionally very
    # long (a title with the whole ad paragraph, a company with its legal name),
    # so they use ``Text`` instead of a bounded ``VARCHAR``. Only the fields we
    # generate or normalise keep a length.
    source: Mapped[str] = mapped_column(String(64), default="")
    source_id: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(Text, default="")
    company: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    location_raw: Mapped[str] = mapped_column(Text, default="")
    area: Mapped[str] = mapped_column(Text, default="")
    employment_type: Mapped[str] = mapped_column(Text, default="")
    salary_raw: Mapped[str] = mapped_column(Text, default="")
    work_mode: Mapped[str] = mapped_column(String(32), default="")

    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    posted_days: Mapped[float | None] = mapped_column(Float, nullable=True)
    geo_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    # True = lolos filter radius/skor (ditampilkan sebagai hasil utama);
    # False = lowongan mentah yang tersaring, ditampilkan di section terpisah.
    passed_filter: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    also_on: Mapped[list[str]] = mapped_column(JSON, default=list)
    breakdown: Mapped[dict[str, float]] = mapped_column(JSON, default=dict)
    reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


__all__ = ["CrawlJob", "JobPosting", "User", "utcnow"]
