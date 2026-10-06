"""Config-driven source adapters.

Three engines cover every portal in scope:

``json``      a JSON API (documented or not), parsed by candidate item paths
``html``      server-rendered markup, parsed by CSS selectors
``nextdata``  a client-rendered page whose data ships inside ``__NEXT_DATA__``
              or a similar embedded payload, with CSS selectors as fallback

Each engine probes its configured endpoint candidates with a single cheap
request, locks onto the first one that returns real records, and remembers it
in ``source_state`` so later runs skip the probing.
"""

from __future__ import annotations

import re
from typing import Any

from jobradar.http.client import BlockedError, FetchError, Session
from jobradar.models import Job
from jobradar.sources.base import BaseSource, FetchResult
from jobradar.textutil import normalize
from jobradar.sources.extract import (
    DEFAULT_FIELD_KEYS,
    css_all,
    dig,
    find_items,
    find_jobs_in_html,
    first_key,
    flatten_scalar,
    maybe_json,
    node_attr,
    node_text,
    soup_of,
)

# ``{name}`` tokens inside ``url_template``. Resolved against the raw record
# with dotted paths, so a portal that builds its job URL from two fields
# (``/loker/{slug}~{company.slug}``) still needs only a template.
_URL_TOKEN_RE = re.compile(r"\{([A-Za-z_][\w.]*)\}")


class _Mixin:
    """Shared field mapping for JSON-shaped records."""

    def field_keys(self) -> dict[str, list[str]]:
        merged = {k: list(v) for k, v in DEFAULT_FIELD_KEYS.items()}
        for key, values in (self.cfg.field_keys or {}).items():
            merged[key] = list(values)
        return merged

    def embedded_paths(self) -> list[str]:
        """Item paths declared anywhere in this source's config."""
        paths = [p for p in (self.cfg.item_paths or []) if p]
        for endpoint in self.cfg.endpoints or []:
            paths.extend(p for p in (getattr(endpoint, "item_paths", None) or []) if p)
        return paths

    def _url_from_record(self, record: dict[str, Any], raw_url: str) -> str:
        template = getattr(self.cfg, "url_template", "") or ""
        if not template:
            return raw_url
        if raw_url.startswith("http"):
            return raw_url
        keys = self.field_keys()

        def slugify(text: str) -> str:
            return normalize(text).replace(" ", "-").strip("-")

        def resolve(name: str) -> str:
            if name in ("slug", "url") and raw_url:
                return raw_url
            # Portals such as Glints build the URL from the job title because
            # the record carries no slug of its own.
            if name == "title_slug":
                return slugify(flatten_scalar(first_key(record, keys["title"])))
            if name == "company_slug":
                return slugify(flatten_scalar(first_key(record, keys["company"])))
            value = dig(record, name)
            if value in (None, "", [], {}):
                value = first_key(record, keys.get(name, [name]))
            return flatten_scalar(value)

        return _URL_TOKEN_RE.sub(lambda match: resolve(match.group(1)), template)

    def map_record(self, record: dict[str, Any]) -> Job | None:
        keys = self.field_keys()
        raw_url = flatten_scalar(first_key(record, keys["url"]))
        return self.make_job(
            title=flatten_scalar(first_key(record, keys["title"])),
            company=flatten_scalar(first_key(record, keys["company"])),
            location=flatten_scalar(first_key(record, keys["location"])),
            url=self._url_from_record(record, raw_url),
            description=flatten_scalar(first_key(record, keys["description"])),
            employment_type=flatten_scalar(first_key(record, keys["employment_type"])),
            salary=flatten_scalar(first_key(record, keys["salary"])),
            posted=flatten_scalar(first_key(record, keys["posted"])),
            source_id=flatten_scalar(first_key(record, keys["id"])),
        )

    def map_records(self, records: list[Any]) -> list[Job]:
        out: list[Job] = []
        for record in records:
            if not isinstance(record, dict):
                continue
            job = self.map_record(record)
            if job is not None:
                out.append(job)
        return out


class JsonSource(_Mixin, BaseSource):
    """Pulls records from one of several candidate JSON endpoints."""

    async def fetch(self) -> FetchResult:
        await self.prepare()
        candidates = self._ordered_endpoints()
        if not candidates:
            return FetchResult([], message="no endpoint candidates configured")
        last_error = ""
        for endpoint in candidates:
            try:
                result = await self._try_endpoint(endpoint)
            except BlockedError as exc:
                raise
            if result is not None:
                if result.jobs or result.item_path:
                    self.session.store.set_source_state(
                        self.id, result.endpoint_used, result.item_path
                    )
                return result
            last_error = f"{endpoint.url} returned no usable JSON records"
        return FetchResult([], message=last_error or "all endpoint candidates failed")

    def _ordered_endpoints(self) -> list[Any]:
        candidates = list(self.cfg.endpoints)
        if not candidates:
            return []
        remembered = self.session.store.get_source_state(self.id)
        if remembered and remembered.get("endpoint"):
            wanted = remembered["endpoint"]
            candidates.sort(key=lambda e: 0 if e.url == wanted else 1)
        return candidates

    async def _try_endpoint(self, endpoint: Any) -> FetchResult | None:
        jobs: list[Job] = []
        item_path = ""
        saw_valid_json = False
        hard_failure = ""

        for keyword in self.keywords():
            for page_index in range(self.max_pages):
                params = self.render_params(endpoint.params, keyword=keyword, page_index=page_index)
                url = self.render(endpoint.url, keyword=keyword, page_index=page_index)
                headers = {**self.warmup_headers, **(endpoint.headers or {})}
                try:
                    if endpoint.method.upper() == "POST":
                        body = {
                            k: self.render(v, keyword=keyword, page_index=page_index)
                            for k, v in (endpoint.json_body or {}).items()
                        }
                        response = await self.session.post(
                            url, json_body=body, params=params, headers=headers
                        )
                    else:
                        response = await self.session.get(
                            url, params=params, headers=headers
                        )
                except FetchError as exc:
                    hard_failure = str(exc)
                    self.log(f"fetch error on {url}: {exc}")
                    continue

                if response.blocked:
                    hard_failure = f"HTTP {response.status} from {url}"
                    break
                if not response.ok:
                    hard_failure = f"HTTP {response.status} from {url}"
                    break

                payload = maybe_json(response.text)
                if payload is None:
                    self.log(f"non-JSON response from {url} (likely blocked or wrong host)")
                    break

                saw_valid_json = True
                paths = list(endpoint.item_paths) + list(self.cfg.item_paths)
                items, path = find_items(payload, paths)
                if not items:
                    break
                item_path = path or item_path
                mapped = self.map_records(items)
                self.log(f"keyword={keyword!r} page={page_index + 1} -> {len(mapped)} jobs")
                jobs.extend(mapped)
                if len(items) < max(1, self.pagination.size // 2) and page_index > 0:
                    break

        if not saw_valid_json:
            return None
        message = hard_failure
        if not jobs and not message:
            # The API is healthy; it simply had nothing for these keywords. Say
            # so, otherwise the report shows a bare "failed" with no reason.
            message = "endpoint answered with valid JSON but no matching records"
        return FetchResult(self.dedupe(jobs), endpoint.url, item_path, message)


class HtmlSource(_Mixin, BaseSource):
    """Scrapes server-rendered markup with CSS selectors."""

    async def fetch(self) -> FetchResult:
        await self.prepare()
        jobs: list[Job] = []
        errors: list[str] = []
        endpoint_used = ""
        item_path = ""
        usable = False
        headers = {**self.warmup_headers, **(self.cfg.headers or {})}

        for keyword in self.keywords():
            for page_index in range(self.max_pages):
                params = self._params(keyword, page_index)
                url = self._search_url()
                try:
                    response = await self.session.get(
                        url, params=params, headers=headers
                    )
                except FetchError as exc:
                    errors.append(str(exc))
                    continue
                if not response.ok:
                    errors.append(f"HTTP {response.status} from {url}")
                    break

                page_jobs, item_path_used = self.parse_page(response.text)
                if page_jobs:
                    usable = True
                    endpoint_used = response.url or url
                    item_path = item_path_used
                    self.log(f"keyword={keyword!r} page={page_index + 1} -> {len(page_jobs)} jobs")
                    jobs.extend(page_jobs)
                elif page_index == 0:
                    self.log(f"no job containers matched on {url}")

        if not jobs and not usable:
            return FetchResult([], endpoint_used, item_path, "; ".join(errors[:3]) or "no matches")
        return FetchResult(self.dedupe(jobs), endpoint_used, item_path, "; ".join(errors[:3]))

    def _search_url(self) -> str:
        if self.cfg.endpoints:
            return self.render(self.cfg.endpoints[0].url)
        return self.cfg.base_url

    def _params(self, keyword: str, page_index: int) -> dict[str, Any]:
        base = self.cfg.endpoints[0].params if self.cfg.endpoints else {}
        params = self.render_params(base, keyword=keyword, page_index=page_index)
        # A location filter is only useful when the portal supports it.
        if self.cfg.location_query and "l" not in params and "where" not in params and "location" not in params:
            params.setdefault("location", self.location_query())
        return params

    # ------------------------------------------------------------------
    def parse_page(self, html: str) -> tuple[list[Job], str]:
        """Extract jobs from rendered markup, falling back to embedded JSON."""
        jobs = self._parse_selectors(html)
        if jobs:
            return jobs, "css"
        items, path = find_jobs_in_html(html, self.embedded_paths())
        if items:
            # Dedupe is the caller's job (``fetch`` accumulates ``self._seen``
            # across pages); doing it here too makes the second pass drop
            # everything, because the keys are already recorded.
            return self.map_records(items), f"embedded.{path}"
        return [], ""

    def _parse_selectors(self, html: str) -> list[Job]:
        selectors = self.cfg.selectors or {}
        containers = selectors.get("container") or []
        if not containers:
            return self._parse_link_pattern(html)
        soup = soup_of(html)
        nodes = css_all(soup, containers)
        if not nodes:
            return self._parse_link_pattern(html)
        jobs: list[Job] = []
        for node in nodes:
            title = node_text(node, selectors.get("title", []))
            if not title:
                continue
            url = node_attr(node, selectors.get("link", []), selectors.get("link_attr", "href"))
            date_node = selectors.get("posted", [])
            posted = node_text(node, date_node)
            datetime_attr = node_attr(node, date_node, "datetime")
            job = self.make_job(
                title=title,
                company=node_text(node, selectors.get("company", [])),
                location=node_text(node, selectors.get("location", [])),
                description=node_text(node, selectors.get("description", [])),
                employment_type=node_text(node, selectors.get("employment_type", [])),
                salary=node_text(node, selectors.get("salary", [])),
                posted=datetime_attr or posted,
                url=url,
            )
            if job is not None:
                jobs.append(job)
        if not jobs:
            return self._parse_link_pattern(html)
        return jobs

    def _parse_link_pattern(self, html: str) -> list[Job]:
        """Fallback: harvest anchors matching a job-URL pattern.

        Layout-independent, which matters for portals that reskin their job
        cards regularly. The anchor text becomes the title; the nearest
        ancestors are searched for company and location text.
        """
        import re

        selectors = self.cfg.selectors or {}
        pattern = selectors.get("link_pattern")
        if not pattern:
            return []
        try:
            regex = re.compile(pattern)
        except re.error:
            return []

        soup = soup_of(html)
        container_sel = selectors.get("container") or []
        jobs: list[Job] = []
        seen_hrefs: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = str(anchor.get("href") or "")
            if not regex.search(href) or href in seen_hrefs:
                continue
            title = anchor.get_text(" ", strip=True)
            if len(title) < 3:
                continue
            seen_hrefs.add(href)

            scope = anchor
            for _ in range(4):
                if scope.parent is None:
                    break
                scope = scope.parent
                if container_sel and any(_matches(scope, sel) for sel in container_sel):
                    break

            job = self.make_job(
                title=title,
                company=node_text(scope, selectors.get("company", [])),
                location=node_text(scope, selectors.get("location", [])),
                description=node_text(scope, selectors.get("description", [])),
                salary=node_text(scope, selectors.get("salary", [])),
                posted=node_text(scope, selectors.get("posted", [])),
                url=href,
            )
            if job is not None:
                jobs.append(job)
        return jobs


class NextDataSource(HtmlSource):
    """Prefers the embedded client-render payload, then falls back to markup."""

    def parse_page(self, html: str) -> tuple[list[Job], str]:
        items, path = find_jobs_in_html(html, self.embedded_paths())
        if items:
            jobs = self.map_records(items)
            if jobs:
                return jobs, f"embedded.{path}"
        jobs = self._parse_selectors(html)
        if jobs:
            return jobs, "css"
        return [], ""


def _matches(node: Any, selector: str) -> bool:
    try:
        return bool(node.select(selector))
    except Exception:
        return False


ENGINES = {
    "json": JsonSource,
    "html": HtmlSource,
    "nextdata": NextDataSource,
}


def build_source(
    cfg: Any,
    session: Session,
    profile: Any,
    *,
    max_keywords: int = 5,
    max_pages: int | None = None,
    verbose: bool = False,
) -> BaseSource:
    engine = str(getattr(cfg, "engine", "html") or "html").lower()
    cls = ENGINES.get(engine)
    if cls is None:
        raise ValueError(f"unknown engine {engine!r} for source {cfg.id!r}")
    return cls(
        cfg,
        session,
        profile,
        max_keywords=max_keywords,
        max_pages=max_pages,
        verbose=verbose,
    )


__all__ = ["ENGINES", "HtmlSource", "JsonSource", "NextDataSource", "build_source"]
