"""Pydantic request/response models for the public API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


# -- auth ------------------------------------------------------------------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    name: str = ""


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: str
    email: EmailStr
    name: str = ""
    created_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class MeOut(BaseModel):
    user: UserOut
    profile: dict[str, Any] | None = None
    warnings: list[dict[str, str]] = Field(default_factory=list)


# -- profile / CV ----------------------------------------------------------
class ProfileOut(BaseModel):
    profile: dict[str, Any] | None = None
    warnings: list[dict[str, str]] = Field(default_factory=list)


class ProfileIn(BaseModel):
    profile: dict[str, Any]


class CvOut(BaseModel):
    text: str
    chars: int
    profile: dict[str, Any]
    source: str
    warnings: list[dict[str, str]] = Field(default_factory=list)


class LocationIn(BaseModel):
    label: str = ""
    lat: float | None = None
    lon: float | None = None
    radius_km: float | None = None


class CenterOut(BaseModel):
    label: str = ""
    lat: float
    lon: float
    radius_km: float


class AreaOut(BaseModel):
    label: str
    distance_km: float


class AreasResponse(BaseModel):
    center: CenterOut
    radius_km: float
    areas: list[AreaOut]


# -- preflight -------------------------------------------------------------
class PreflightIn(BaseModel):
    live: bool = False


class CheckOut(BaseModel):
    id: str
    label: str
    status: str
    detail: str = ""


class PreflightOut(BaseModel):
    ok: bool
    checks: list[CheckOut]
    sources: list[str] = Field(default_factory=list)
    live: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


# -- crawls ----------------------------------------------------------------
class CrawlIn(BaseModel):
    sources: list[str] | None = None
    max_keywords: int | None = None
    max_pages: int | None = None
    min_score: float = 0.0
    include_far: bool = False
    allow_risky: bool = False
    refresh: bool = False
    # Detail pages to fetch for the top-ranked postings that lack a full
    # description. Omitted (None) means the platform default
    # (``jobradar.pipeline.DEFAULT_ENRICH``); 0 disables the pass.
    enrich: int | None = Field(default=None, ge=0, le=100)


class CrawlOut(BaseModel):
    id: str
    status: str
    phase: str = ""
    result_count: int = 0
    notes: list[str] = Field(default_factory=list)
    error: str = ""
    seconds: float = 0.0
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


# -- jobs ------------------------------------------------------------------
class JobsMeta(BaseModel):
    profile: str = ""
    center: str = ""
    radius_km: float = 0.0
    total_jobs: int = 0
    passed_jobs: int = 0
    weights: dict[str, float] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    crawl_id: str | None = None
    # Fingerprint of the profile the returned rows belong to.
    profile_hash: str = ""
    # Rows stored for a different (earlier) profile, hidden from this list.
    stale_jobs: int = 0


class JobsResponse(BaseModel):
    meta: JobsMeta
    jobs: list[dict[str, Any]] = Field(default_factory=list)


__all__ = [
    "AreaOut",
    "AreasResponse",
    "CenterOut",
    "CheckOut",
    "CrawlIn",
    "CrawlOut",
    "CvOut",
    "JobsMeta",
    "JobsResponse",
    "LocationIn",
    "LoginIn",
    "MeOut",
    "PreflightIn",
    "PreflightOut",
    "ProfileIn",
    "ProfileOut",
    "RegisterIn",
    "TokenOut",
    "UserOut",
]
