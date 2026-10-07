"""Base source adapter."""

from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from jobradar.config import Profile, SourceConfig
from jobradar.http.client import BlockedError, FetchError, Session
from jobradar.models import Job
from jobradar.sources.detail import extract_description
from jobradar.textutil import (
    detect_work_mode,
    extract_years_experience,
    parse_age_days,
    strip_html,
)

MAX_DESCRIPTION_CHARS = 6000

_WS_RE = re.compile(r"\s{2,}")


def _meta_content(html: str, name: str) -> str:
    """Pull the ``content`` of ``<meta name="name" ...>``, in either attribute order."""
    if not html or not name:
        return ""
    quoted = re.escape(name)
    tag = re.compile(r"<meta\b[^>]*\bname=[\"']" + quoted + r"[\"'][^>]*>", re.I)
    for candidate in tag.findall(html):
        found = re.search(r"\bcontent=[\"']([^\"']*)[\"']", candidate, re.I)
        if found:
            return found.group(1)
    reverse = re.compile(
        r"<meta\b[^>]*\bcontent=[\"']([^\"']*)[\"'][^>]*\bname=[\"']"
        + quoted
        + r"[\"'][^>]*>",
        re.I,
    )
    found = reverse.search(html)
    return found.group(1) if found else ""


@dataclass
class Pagination:
    """How a portal walks through result pages."""

    style: str = "page"  # page | offset | start
    param: str = "page"
    size: int = 20
    size_param: str = ""
    base: int = 1  # first value for `page`; 0 for `offset`/`start`

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Pagination":
        data = data or {}
        style = str(data.get("style", "page")).lower()
        default_base = 0 if style in ("offset", "start") else 1
        return cls(
            style=style,
            param=str(data.get("param", "page")),
            size=int(data.get("size", 20)),
            size_param=str(data.get("size_param", "")),
            base=int(data.get("base", default_base)),
        )

    def value(self, page_index: int) -> int:
        """page_index is 0-based."""
        if self.style == "page":
            return self.base + page_index
        if self.style == "offset":
            return self.base + page_index * self.size
        if self.style == "start":
            return self.base + page_index * self.size
        return page_index


@dataclass
class FetchResult:
    jobs: list[Job]
    endpoint_used: str = ""
    item_path: str = ""
    message: str = ""


class BaseSource(abc.ABC):
    """One job portal."""

    def __init__(
        self,
        cfg: SourceConfig,
        session: Session,
        profile: Profile,
        *,
        max_keywords: int = 5,
        max_pages: int | None = None,
        verbose: bool = False,
    ) -> None:
        self.cfg = cfg
        self.session = session
        self.profile = profile
        self.max_keywords = max_keywords
        self.max_pages = max_pages or cfg.max_pages
        self.verbose = verbose
        self.pagination = Pagination.from_dict(cfg.pagination)
        self._seen: set[str] = set()
        self._prepared = False
        # Headers discovered during ``prepare`` (e.g. an anti-CSRF token) and
        # replayed on every request this source makes.
        self.warmup_headers: dict[str, str] = {}

    # ------------------------------------------------------------------
    @property
    def id(self) -> str:
        return self.cfg.id

    @property
    def name(self) -> str:
        return self.cfg.name

    @property
    def risk(self) -> str:
        return self.cfg.risk

    def keywords(self) -> list[str]:
        pool = self.cfg.keywords or self.profile.keywords
        return [k for k in pool[: self.max_keywords] if k.strip()]

    def location_query(self) -> str:
        return self.cfg.location_query or self.profile.center_label

    def log(self, message: str) -> None:
        if self.verbose:
            print(f"    [{self.id}] {message}")

    # ------------------------------------------------------------------
    async def prepare(self) -> None:
        """Run the optional warm-up once before the first API call.

        Portals such as Talentics serve their job JSON only to a client that
        already carries the session cookies *and* the anti-CSRF token from the
        HTML page. The warm-up GET travels through the same ``Session``, so the
        cookie jar fills up, and the token lifted from the page's ``<meta>``
        tag is replayed as a header on every later request. Always live (never
        cached) because the token is bound to the session cookie.
        """
        if self._prepared:
            return
        self._prepared = True
        conf = dict(self.cfg.warmup or {})
        url = str(conf.get("url") or "").strip()
        if not url or self.session is None:
            return
        request_headers = {
            str(k): self.render(str(v)) for k, v in (conf.get("headers") or {}).items()
        }
        try:
            response = await self.session.get(url, headers=request_headers, ttl=0)
        except (FetchError, BlockedError) as exc:
            self.log(f"warm-up failed: {exc}")
            return
        if not response.ok:
            self.log(f"warm-up HTTP {response.status} from {url}")
        headers: dict[str, str] = {}
        meta = str(conf.get("csrf_meta") or "")
        if meta:
            token = _meta_content(response.text, meta)
            if token:
                headers[str(conf.get("csrf_header") or "X-CSRF-TOKEN")] = token
        for key, value in (conf.get("extra_headers") or {}).items():
            headers[str(key)] = self.render(str(value))
        self.warmup_headers = headers
        if headers:
            self.log(f"warm-up {url} -> headers {sorted(headers)}")

    def render(self, template: str, *, keyword: str = "", page_index: int = 0) -> Any:
        """Substitute ``{keyword}``/``{page}``/``{offset}`` style placeholders."""
        if not isinstance(template, str):
            return template
        context = {
            "keyword": keyword,
            "location": self.location_query(),
            "page": self.pagination.value(page_index),
            "offset": self.pagination.value(page_index),
            "limit": self.pagination.size,
            "size": self.pagination.size,
        }
        try:
            return template.format(**context)
        except (KeyError, IndexError, ValueError):
            return template

    def render_params(self, params: dict[str, Any] | None, *, keyword: str, page_index: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in (params or {}).items():
            rendered_key = self.render(key, keyword=keyword, page_index=page_index)
            if isinstance(value, dict):
                out[rendered_key] = self.render_params(value, keyword=keyword, page_index=page_index)
            elif isinstance(value, list):
                out[rendered_key] = [
                    self.render(v, keyword=keyword, page_index=page_index) for v in value
                ]
            else:
                out[rendered_key] = self.render(value, keyword=keyword, page_index=page_index)
        # Inject pagination unless the source opts out (``inject: false``), e.g.
        # portals that paginate through a body field instead of a query param.
        settings = self.cfg.pagination or {}
        if settings.get("inject", True):
            value = self.pagination.value(page_index)
            if self.pagination.param:
                out[self.pagination.param] = value
            if self.pagination.size_param and self.pagination.size_param not in out:
                out[self.pagination.size_param] = self.pagination.size
        return out

    def absolute(self, url: str) -> str:
        if not url:
            return ""
        if url.startswith("http://") or url.startswith("https://"):
            return url
        base = self.cfg.base_url.rstrip("/")
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("/"):
            return base + url
        return base + "/" + url

    # ------------------------------------------------------------------
    def make_job(
        self,
        *,
        title: str | None,
        company: str | None = "",
        location: str | None = "",
        url: str | None = "",
        description: str | None = "",
        employment_type: str | None = "",
        salary: str | None = "",
        posted: str | None = "",
        source_id: str | None = "",
        work_mode: str | None = "",
    ) -> Job | None:
        clean_title = _WS_RE.sub(" ", (title or "")).strip()
        if len(clean_title) < 3:
            return None
        clean_desc = strip_html(description or "") if "<" in (description or "") else (description or "")
        clean_desc = _WS_RE.sub(" ", clean_desc).strip()[:MAX_DESCRIPTION_CHARS]

        job = Job(
            source=self.id,
            source_id=str(source_id or "").strip() or _slug(clean_title, company),
            title=clean_title,
            company=_WS_RE.sub(" ", (company or "")).strip(),
            location_raw=_WS_RE.sub(" ", (location or "")).strip(),
            url=self.absolute(url or ""),
            description=clean_desc,
            employment_type=_WS_RE.sub(" ", (employment_type or "")).strip(),
            salary_raw=_WS_RE.sub(" ", (salary or "")).strip(),
            posted_raw=(posted or "").strip(),
            work_mode=(work_mode or detect_work_mode(clean_desc)).lower(),
        )
        job.posted_days = parse_age_days(job.posted_raw)
        job.years_required = extract_years_experience(f"{job.title} {clean_desc}")
        return job

    # ------------------------------------------------------------------
    def refresh_derived(self, job: Job) -> None:
        """Recompute fields that depend on the description text.

        ``make_job`` derives these from whatever the list endpoint returned; a
        richer body from the detail page can change both, so the enrichment
        pass re-runs the same extraction before the job is re-scored.
        """
        blob = f"{job.title} {job.description}"
        job.years_required = extract_years_experience(blob)
        if not job.work_mode:
            job.work_mode = detect_work_mode(job.description)

    async def enrich(self, job: Job) -> bool:
        """Fetch a posting's detail page and fill in its description.

        Returns ``True`` only when this call made the description longer, so
        the caller can report how many postings were actually improved. A
        missing URL, a transport failure, or a page without a usable body all
        return ``False`` without raising — enrichment is best-effort and must
        never sink a run.
        """
        url = job.url or ""
        if not url.startswith(("http://", "https://")):
            return False
        conf = dict(self.cfg.detail or {})
        headers = {str(k): self.render(str(v)) for k, v in (conf.get("headers") or {}).items()}
        headers = {**self.warmup_headers, **headers}
        try:
            response = await self.session.get(url, headers=headers)
        except (FetchError, BlockedError) as exc:
            self.log(f"enrich gagal {url}: {exc}")
            return False
        if not response.ok:
            self.log(f"enrich HTTP {response.status} {url}")
            return False
        description = extract_description(
            response.text,
            selectors=conf.get("selectors") or [],
            json_paths=conf.get("json_paths") or [],
            meta=conf.get("meta") or [],
            record_id=job.source_id,
        )
        if len(description) <= len(job.description or ""):
            return False
        job.description = description
        self.refresh_derived(job)
        self.log(f"enrich {job.title[:40]!r} -> {len(description)} karakter")
        return True

    def dedupe(self, jobs: Iterable[Job]) -> list[Job]:
        """Drop repeats within a single source run."""
        out: list[Job] = []
        for job in jobs:
            key = job.source_id or f"{job.title}|{job.company}"
            if key in self._seen:
                continue
            self._seen.add(key)
            out.append(job)
        return out

    # ------------------------------------------------------------------
    @abc.abstractmethod
    async def fetch(self) -> FetchResult:
        """Collect postings for this portal."""


def _slug(*parts: str | None) -> str:
    from jobradar.textutil import normalize

    joined = " ".join(p or "" for p in parts)
    return normalize(joined).replace(" ", "-")[:80]


__all__ = ["BaseSource", "FetchResult", "Pagination"]
