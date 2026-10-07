"""Configuration loading.

Two YAML files drive everything:

``config/profile.yaml``  the structured version of your CV + ranking weights
``config/sources.yaml``  which portals to hit, and how politely
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

# --------------------------------------------------------------------------
# HTTP / politeness
# --------------------------------------------------------------------------


@dataclass
class HttpConfig:
    """Per-domain politeness knobs. Defaults are deliberately conservative."""

    base_delay: float = 4.0
    max_delay: float = 120.0
    jitter: float = 2.0
    timeout: float = 25.0
    max_retries: int = 3
    cache_ttl: int = 21600  # 6h
    concurrency: int = 1
    circuit_threshold: int = 4
    circuit_cooldown: float = 180.0
    respect_retry_after: bool = True
    use_proxies: bool = False
    proxies: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "HttpConfig":
        return _build(cls, data or {})


@dataclass
class EndpointCandidate:
    """A URL template to probe for a source, tried in order."""

    url: str
    method: str = "GET"
    params: dict[str, Any] = field(default_factory=dict)
    json_body: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)
    item_paths: list[str] = field(default_factory=list)
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EndpointCandidate":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class SourceConfig:
    id: str
    name: str
    enabled: bool = True
    risk: str = "low"  # low | medium | high
    engine: str = "html"  # html | json | nextdata
    base_url: str = ""
    requires_js: bool = False
    max_pages: int = 2
    location_query: str = "Jakarta"
    url_template: str = ""
    requires_env: str = ""
    keywords: list[str] = field(default_factory=list)
    endpoints: list[EndpointCandidate] = field(default_factory=list)
    selectors: dict[str, Any] = field(default_factory=dict)
    field_keys: dict[str, list[str]] = field(default_factory=dict)
    item_paths: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    pagination: dict[str, Any] = field(default_factory=dict)
    # Optional one-time warm-up: some portals answer their listing API only for
    # a client that already holds the cookies and anti-CSRF token handed out by
    # the HTML page. See ``BaseSource.prepare``.
    warmup: dict[str, Any] = field(default_factory=dict)
    # How to lift the posting body out of a *detail* page during the enrichment
    # pass. Optional: the extractor in ``jobradar/sources/detail.py`` has generic
    # defaults, so a portal only needs this when its markup is unusual.
    #   selectors:  CSS selectors whose text is the description
    #   json_paths: dotted paths inside an embedded JSON payload
    #   meta:       <meta> names/properties (default og:description, description)
    #   headers:    extra request headers for the detail fetch
    detail: dict[str, Any] = field(default_factory=dict)
    http: HttpConfig = field(default_factory=HttpConfig)
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any], defaults: HttpConfig) -> "SourceConfig":
        payload = dict(data)
        payload["endpoints"] = [
            EndpointCandidate.from_dict(e) for e in payload.get("endpoints", [])
        ]
        merged = asdict(defaults)
        merged.update(payload.get("http") or {})
        payload["http"] = HttpConfig.from_dict(merged)
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in payload.items() if k in known})


# --------------------------------------------------------------------------
# Profile (the CV, structured)
# --------------------------------------------------------------------------


@dataclass
class SkillGroup:
    name: str
    weight: float
    terms: list[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SkillGroup":
        return cls(
            name=str(data.get("name", "skill")),
            weight=float(data.get("weight", 1.0)),
            terms=[str(t).lower() for t in data.get("terms", [])],
        )


@dataclass
class Profile:
    name: str
    headline: str
    years_experience: float
    seniority: str
    titles_primary: list[str]
    titles_secondary: list[str]
    titles_exclude: list[str]
    skill_groups: list[SkillGroup]
    sector_high: list[str]
    sector_mid: list[str]
    sector_low: list[str]
    keywords: list[str]
    languages: list[str]
    work_modes: list[str]
    center_label: str
    center_lat: float
    center_lon: float
    radius_km: float
    weights: dict[str, float]
    freshness_curve: list[tuple[float, float]]
    score_floor: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def all_titles(self) -> list[str]:
        return self.titles_primary + self.titles_secondary

    def weight(self, key: str) -> float:
        return float(self.weights.get(key, 0.0))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        geo = data.get("center") or {}
        curve = [
            (float(item[0]), float(item[1]))
            for item in (data.get("freshness_curve") or [])
        ] or [(3, 1.0), (7, 0.9), (14, 0.75), (30, 0.55), (60, 0.35), (10_000, 0.15)]
        # Scoring walks the curve and takes the first limit >= posting age, so
        # a reordered YAML must not silently invert the freshness ranking.
        curve.sort(key=lambda item: item[0])
        return cls(
            name=str(data.get("name", "Candidate")),
            headline=str(data.get("headline", "")),
            years_experience=float(data.get("years_experience", 0)),
            seniority=str(data.get("seniority", "mid")),
            titles_primary=[str(x) for x in data.get("titles_primary", [])],
            titles_secondary=[str(x) for x in data.get("titles_secondary", [])],
            titles_exclude=[str(x) for x in data.get("titles_exclude", [])],
            skill_groups=[
                SkillGroup.from_dict(g) for g in data.get("skill_groups", [])
            ],
            sector_high=[str(x).lower() for x in data.get("sector_high", [])],
            sector_mid=[str(x).lower() for x in data.get("sector_mid", [])],
            sector_low=[str(x).lower() for x in data.get("sector_low", [])],
            keywords=[str(x) for x in data.get("keywords", [])],
            languages=[str(x) for x in data.get("languages", [])],
            work_modes=[str(x).lower() for x in data.get("work_modes", ["onsite"])],
            center_label=str(geo.get("label", "Cawang, Jakarta Timur")),
            center_lat=float(geo.get("lat", -6.2430)),
            center_lon=float(geo.get("lon", 106.8680)),
            radius_km=float(geo.get("radius_km", 12.0)),
            weights={k: float(v) for k, v in (data.get("weights") or {}).items()},
            freshness_curve=curve,
            score_floor=float(data.get("score_floor", 0.0)),
            notes=[str(n) for n in data.get("notes", [])],
        )


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


@dataclass
class AppConfig:
    profile: Profile
    sources: list[SourceConfig]
    default_http: HttpConfig
    cache_path: str = "data/jobradar.sqlite3"
    output_dir: str = "data/out"
    user_agent_pool: list[str] = field(default_factory=list)
    include_disabled: bool = False

    def enabled_sources(self, only: list[str] | None = None) -> list[SourceConfig]:
        import os

        out: list[SourceConfig] = []
        for source in self.sources:
            if only and source.id not in only:
                continue
            if source.enabled:
                out.append(source)
            elif source.requires_env and os.environ.get(source.requires_env):
                # Auto-enable key-gated sources (e.g. an aggregator API) once
                # the operator has supplied the credential.
                out.append(source)
        return out


def _build(cls, data: dict[str, Any]):
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand_env(value: Any) -> Any:
    """Recursively substitute ``${VAR}`` placeholders from the environment."""
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return _expand_env(payload)


def load_profile(path: Path) -> Profile:
    return Profile.from_dict(load_yaml(path))


def parse_sources(
    payload: dict[str, Any], default_http: HttpConfig, origin: str = "sources.yaml"
) -> tuple[list[SourceConfig], list[str]]:
    pool = [str(x) for x in payload.get("user_agent_pool", [])]
    sources = [
        SourceConfig.from_dict(entry, default_http)
        for entry in payload.get("sources", [])
    ]
    if not sources:
        raise ValueError(f"{origin} declares no sources")
    return sources, pool


def load_sources(path: Path, default_http: HttpConfig) -> tuple[list[SourceConfig], list[str]]:
    return parse_sources(load_yaml(path), default_http, origin=str(path))


def load_config(config_dir: str | Path = "config", **overrides: Any) -> AppConfig:
    config_dir = Path(config_dir)
    profile = load_profile(config_dir / "profile.yaml")

    raw_sources = load_yaml(config_dir / "sources.yaml")
    defaults = HttpConfig.from_dict(raw_sources.get("defaults") or {})
    sources, pool = parse_sources(raw_sources, defaults, origin=str(config_dir / "sources.yaml"))

    app = raw_sources.get("app") or {}
    app.update({k: v for k, v in overrides.items() if v is not None})
    if profile.radius_km and "radius_km" in overrides and overrides["radius_km"]:
        profile.radius_km = float(overrides["radius_km"])

    return AppConfig(
        profile=profile,
        sources=sources,
        default_http=defaults,
        cache_path=str(app.get("cache_path", "data/jobradar.sqlite3")),
        output_dir=str(app.get("output_dir", "data/out")),
        user_agent_pool=pool,
        include_disabled=bool(app.get("include_disabled", False)),
    )


__all__ = [
    "AppConfig",
    "EndpointCandidate",
    "HttpConfig",
    "Profile",
    "SkillGroup",
    "SourceConfig",
    "load_config",
    "load_profile",
    "load_yaml",
    "parse_sources",
]
