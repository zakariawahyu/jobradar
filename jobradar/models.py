"""Core data model."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from jobradar.textutil import normalize


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(slots=True)
class Job:
    """A single normalized job posting."""

    source: str
    source_id: str
    title: str
    company: str = ""
    location_raw: str = ""
    url: str = ""
    description: str = ""
    employment_type: str = ""
    salary_raw: str = ""
    posted_raw: str = ""
    work_mode: str = ""

    # Geo enrichment
    area: str = ""
    lat: float | None = None
    lon: float | None = None
    distance_km: float | None = None
    geo_confidence: float = 0.0

    # Derived / ranking
    posted_days: float | None = None
    years_required: float | None = None
    score: float = 0.0
    breakdown: dict[str, float] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    also_on: list[str] = field(default_factory=list)

    fetched_at: str = field(default_factory=_now_iso)

    # ------------------------------------------------------------------
    @property
    def dedupe_key(self) -> str:
        """Stable identity used to collapse the same role across portals."""
        basis = f"{normalize(self.company)}|{normalize(self.title)}"
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]

    @property
    def job_id(self) -> str:
        basis = f"{self.source}|{self.source_id or self.url or self.title}"
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Job":
        allowed = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in payload.items() if k in allowed})


@dataclass(slots=True)
class SourceReport:
    """Per-source outcome, surfaced in reports and ``diagnose``."""

    source: str
    name: str
    enabled: bool = True
    ok: bool = False
    jobs_found: int = 0
    http_requests: int = 0
    throttled: int = 0
    from_cache: int = 0
    seconds: float = 0.0
    endpoint_used: str = ""
    message: str = ""
    final_delay: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


__all__ = ["Job", "SourceReport"]
