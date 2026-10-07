"""Orchestration: fetch -> dedupe -> geocode -> score -> rank."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jobradar.cache import Store
from jobradar.config import AppConfig, SourceConfig
from jobradar.geo import annotate_distance
from jobradar.http.client import BlockedError, FetchError, PoliteClient
from jobradar.http.proxies import ProxyPool
from jobradar.models import Job, SourceReport
from jobradar.scoring import Ranker
from jobradar.sources.base import BaseSource
from jobradar.sources.generic import build_source

# A description at least this long is treated as the real posting body, so the
# enrichment pass spends no requests on it. Below it, the detail page is likely
# to add something the ranker cares about.
ENRICH_MIN_DESCRIPTION_CHARS = 600

# How many detail pages the web-facing entry points fetch when the caller does
# not say. A crawl from the dashboard should not come back with empty Glints
# bodies and JobStreet teasers just because nobody ticked a box, so on the
# platform enrichment is on by default. The CLI keeps its own default of 0: an
# explicit ``--enrich N`` there is the opt-in.
DEFAULT_ENRICH = 20


@dataclass
class RunResult:
    # ``jobs`` holds the postings that passed the radius/score filter.
    # ``all_jobs`` keeps every unique scored posting (the "raw" set), so the
    # platform can show the filtered-out ones in a separate section.
    jobs: list[Job] = field(default_factory=list)
    all_jobs: list[Job] = field(default_factory=list)
    reports: list[SourceReport] = field(default_factory=list)
    limiter: dict[str, Any] = field(default_factory=dict)
    cache: dict[str, int] = field(default_factory=dict)
    profile_name: str = ""
    center: str = ""
    radius_km: float = 0.0
    started_at: str = ""
    finished_at: str = ""
    seconds: float = 0.0
    weights: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": {
                "profile": self.profile_name,
                "center": self.center,
                "radius_km": self.radius_km,
                "generated_at": self.finished_at,
                "seconds": round(self.seconds, 2),
                "weights": self.weights,
                "total_jobs": len(self.jobs),
                "notes": self.notes,
            },
            "sources": [r.to_dict() for r in self.reports],
            "limiter": self.limiter,
            "cache": self.cache,
            "jobs": [job.to_dict() for job in self.jobs],
        }


def select_sources(
    config: AppConfig, only: list[str] | None, allow_risky: bool
) -> list[SourceConfig]:
    """Active sources for a run.

    A source is included when it is explicitly enabled, when ``--allow-risky``
    opts into a high-risk portal, or when it declares ``requires_env`` and that
    environment variable is present (used for key-gated aggregator APIs).
    """
    import os

    out: list[SourceConfig] = []
    for source in config.sources:
        if only and source.id not in only:
            continue
        if source.enabled:
            out.append(source)
        elif allow_risky and source.risk == "high":
            out.append(source)
        elif source.requires_env and os.environ.get(source.requires_env):
            out.append(source)
    return out


async def _run_one(
    source_cfg: SourceConfig,
    client: PoliteClient,
    adapter: BaseSource,
    *,
    verbose: bool,
) -> tuple[list[Job], SourceReport]:
    report = SourceReport(
        source=source_cfg.id, name=source_cfg.name, enabled=source_cfg.enabled
    )
    session = adapter.session
    started = time.monotonic()
    try:
        result = await adapter.fetch()
        report.jobs_found = len(result.jobs)
        report.endpoint_used = result.endpoint_used
        report.message = result.message[:400]
        report.ok = bool(result.jobs)
        return result.jobs, report
    except BlockedError as exc:
        report.ok = False
        report.message = f"diblokir: {exc}"[:400]
        return [], report
    except FetchError as exc:
        report.ok = False
        report.message = f"gagal: {exc}"[:400]
        return [], report
    except Exception as exc:  # noqa: BLE001 - one bad adapter must not kill the run
        report.ok = False
        report.message = f"error internal: {type(exc).__name__}: {exc}"[:400]
        return [], report
    finally:
        report.seconds = round(time.monotonic() - started, 2)
        stats = session.stats
        report.http_requests = stats.requests
        report.throttled = stats.throttled
        report.from_cache = stats.from_cache
        report.final_delay = round(client.limiter.state(source_cfg.id).current_delay, 2)


def _merge_duplicates(jobs: list[Job]) -> list[Job]:
    """Collapse the same role found on several portals into one record."""
    groups: dict[str, list[Job]] = {}
    for job in jobs:
        groups.setdefault(job.dedupe_key, []).append(job)

    merged: list[Job] = []
    for group in groups.values():
        if len(group) == 1:
            merged.append(group[0])
            continue
        # Prefer the record with the richest data, then the longest description.
        group.sort(
            key=lambda j: (
                bool(j.description),
                len(j.description),
                bool(j.location_raw),
                bool(j.url),
            ),
            reverse=True,
        )
        keeper = group[0]
        others = group[1:]
        keeper.also_on = sorted({j.source for j in others if j.source != keeper.source})
        for sibling in others:
            keeper.also_on = sorted(set(keeper.also_on) | set(sibling.also_on))
            for attr in ("location_raw", "url", "salary_raw", "posted_raw", "work_mode"):
                if not getattr(keeper, attr) and getattr(sibling, attr):
                    setattr(keeper, attr, getattr(sibling, attr))
        merged.append(keeper)
    return merged


async def run_pipeline(
    config: AppConfig,
    *,
    only: list[str] | None = None,
    radius_km: float | None = None,
    include_far: bool = False,
    max_keywords: int = 5,
    max_pages: int | None = None,
    allow_risky: bool = False,
    refresh: bool = False,
    verbose: bool = False,
    min_score: float = 0.0,
    enrich: int = 0,
    store: Store | None = None,
) -> RunResult:
    profile = config.profile
    if radius_km:
        profile.radius_km = float(radius_km)

    sources = select_sources(config, only, allow_risky)
    result = RunResult(
        profile_name=profile.name,
        center=profile.center_label,
        radius_km=profile.radius_km,
        started_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        weights=Ranker.from_profile(profile).effective_weights(),
    )
    if not sources:
        result.notes.append("tidak ada sumber aktif")
        return result

    owns_store = store is None
    store = store or Store(config.cache_path)
    if refresh:
        removed = store.invalidate_http()
        if verbose:
            print(f"  cache dibersihkan: {removed} entri")

    proxy_pool = ProxyPool.from_config(
        config.default_http.proxies, config.default_http.use_proxies
    )
    client = PoliteClient(
        store,
        ua_pool=config.user_agent_pool,
        proxy_pool=proxy_pool,
        verbose=verbose,
    )
    # One adapter (and therefore one HTTP session) per source, built here so it
    # is still available, with its session, after the gather — the enrichment
    # pass reuses the same identity and cookie jar to fetch detail pages.
    adapters: dict[str, BaseSource] = {}
    for source in sources:
        session = client.session_for(source)
        adapters[source.id] = build_source(
            source,
            session,
            profile,
            max_keywords=max_keywords,
            max_pages=max_pages,
            verbose=verbose,
        )

    started = time.monotonic()
    try:
        tasks = [
            _run_one(source, client, adapters[source.id], verbose=verbose)
            for source in sources
        ]
        gathered = await asyncio.gather(*tasks, return_exceptions=True)

        raw: list[Job] = []
        for source, outcome in zip(sources, gathered):
            if isinstance(outcome, BaseException):
                result.reports.append(
                    SourceReport(
                        source=source.id,
                        name=source.name,
                        enabled=source.enabled,
                        ok=False,
                        message=f"{type(outcome).__name__}: {outcome}"[:400],
                    )
                )
                continue
            jobs, report = outcome
            result.reports.append(report)
            raw.extend(jobs)

        result.cache = store.cache_stats()
        result.limiter = client.limiter.snapshot()

        # ---- post-processing (sessions still open for enrichment) --------
        unique = _merge_duplicates(raw)
        for job in unique:
            annotate_distance(job, profile.center_lat, profile.center_lon)

        ranker = Ranker.from_profile(profile, include_far=include_far)
        scored = [ranker.score(job) for job in unique]
        enriched = 0
        if enrich > 0:
            enriched = await _enrich_top(adapters, scored, ranker, enrich, verbose)
            if enriched:
                # A richer body changes skills/sector/seniority, so re-score
                # before the filter and ranking below run.
                scored = [ranker.score(job) for job in scored]
    finally:
        await client.aclose()

    kept = [
        job
        for job in scored
        if ranker.within_radius(job) and job.score >= max(min_score, profile.score_floor)
    ]
    kept.sort(key=lambda j: (-j.score, j.distance_km if job_distance_known(j) else 1e9))

    result.jobs = kept
    result.all_jobs = scored
    result.seconds = round(time.monotonic() - started, 2)
    result.finished_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    if enriched:
        result.notes.append(f"{enriched} lowongan diperkaya dari halaman detail")
    dropped = len(scored) - len(kept)
    result.notes.append(
        f"{len(raw)} lowongan mentah -> {len(unique)} unik -> {len(kept)} lolos filter"
        f" (radius {profile.radius_km:.0f} km)"
    )
    if dropped:
        result.notes.append(f"{dropped} lowongan dibuang karena di luar radius/skor minimum")

    store.upsert_jobs(result.jobs)
    if owns_store:
        store.close()
    return result


async def _enrich_top(
    adapters: dict[str, BaseSource],
    scored: list[Job],
    ranker: Ranker,
    limit: int,
    verbose: bool,
) -> int:
    """Fetch detail pages for the best postings that lack a full description.

    Only postings the ranker would actually keep are enriched, and only those
    whose description is still thin — spending a request on top-ranked jobs that
    already carry a body is pure waste. Returns how many bodies improved.
    """
    ranked = sorted(scored, key=lambda j: -j.score)
    attempted = improved = 0
    for job in ranked:
        if attempted >= limit:
            break
        if not ranker.within_radius(job):
            continue
        if len(job.description or "") >= ENRICH_MIN_DESCRIPTION_CHARS:
            continue
        adapter = adapters.get(job.source)
        if adapter is None:
            continue
        attempted += 1
        if await adapter.enrich(job):
            improved += 1
    if verbose and attempted:
        print(f"  enrich: {improved}/{attempted} deskripsi diperkaya dari halaman detail")
    return improved


def job_distance_known(job: Job) -> bool:
    return job.distance_km is not None


def write_json(result: RunResult, path: str | Path) -> Path:
    import json

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        json.dump(result.to_dict(), handle, ensure_ascii=False, indent=1)
    return target


__all__ = ["RunResult", "job_distance_known", "run_pipeline", "select_sources", "write_json"]
