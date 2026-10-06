"""Extraction primitives shared by every source adapter.

Undocumented portals change their payload shape without notice, so the
extraction layer is deliberately tolerant: it tries configured paths first and
falls back to structural discovery, then records whichever path worked so the
next run goes straight to it.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Sequence

from bs4 import BeautifulSoup

from jobradar.textutil import strip_html

TITLE_HINTS = frozenset(
    {"title", "position", "jobtitle", "job_title", "name", "role", "designation"}
)
COMPANY_HINTS = frozenset(
    {"company", "companyname", "company_name", "employer", "organization", "organisation"}
)

# Payload branches that hold framework/config data instead of job records.
# Apollo/Redux snapshots mix large feature-flag and filter arrays in next to
# the real job list; without this guard the structural search returns those as
# "jobs" (a live Glints page ships 20 filter locations beside 4 real jobs).
_NON_JOB_KEY_RE = re.compile(
    r"feature|flag|config|experiment|tracking|suggest|icon|translat|locale|plugin|manifest|filter",
    re.I,
)
# Keys that only ever appear on a real job record. A record whose sole
# title-ish key is a bare ``name`` (locations, filters, feature flags) is not a
# job posting.
_JOB_FIELD_KEYS = frozenset(
    {
        "title", "position", "jobtitle", "job_title", "role", "designation",
        "company", "companyname", "company_name", "employer", "organization", "organisation",
        "url", "link", "joburl", "job_url", "permalink", "slug",
        "id", "_id", "jobid", "job_id", "uuid", "code",
        "description", "jobdescription", "job_description",
        "location", "locationname", "location_name", "city",
        "postedat", "posted_at", "createdat", "created_at", "dateposted",
        "salary", "employmenttype", "employment_type", "skills", "type",
    }
)

# Candidate JSON keys per normalized field, best-first.
DEFAULT_FIELD_KEYS: dict[str, list[str]] = {
    "title": ["title", "position", "jobTitle", "job_title", "name", "role", "designation"],
    "company": [
        "company.name", "companyName", "company_name", "company", "employer.name",
        "employer", "organization.name", "organisation.name", "tenant.name", "hiringOrganization.name",
    ],
    "location": [
        "location", "locationName", "location_name", "city", "city.name",
        "jobLocation", "workplace", "workplace.name", "location.city",
        "address", "place", "region", "province",
    ],
    "url": ["url", "link", "jobUrl", "job_url", "jobURL", "shareUrl", "permalink", "externalUrl", "slug"],
    "description": [
        "description", "jobDescription", "job_description", "descriptionHtml",
        "description_html", "requirements", "requirement", "details", "content",
    ],
    "employment_type": [
        "employmentType", "employment_type", "type", "jobType", "job_type",
        "contractType", "employment", "workType",
    ],
    "salary": [
        "salary", "salaryRange", "salary_range", "salaryText", "salaryRangeText",
        "compensation", "salaryMin", "salary_max",
    ],
    "posted": [
        "postedAt", "posted_at", "createdAt", "created_at", "publishedAt",
        "published_at", "datePosted", "date_posted", "updatedAt", "createdOn", "postDate",
    ],
    "id": ["id", "_id", "jobId", "job_id", "uuid", "slug", "code", "externalId"],
}


# --------------------------------------------------------------------------
# JSON traversal
# --------------------------------------------------------------------------


def dig(payload: Any, path: str) -> Any:
    """Resolve a dotted path, tolerating list indices and missing keys."""
    if not path:
        return payload
    node = payload
    for part in path.split("."):
        if node is None:
            return None
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list):
            if part.isdigit():
                idx = int(part)
                node = node[idx] if 0 <= idx < len(node) else None
            else:
                collected = []
                for entry in node:
                    if isinstance(entry, dict) and part in entry:
                        collected.append(entry[part])
                node = collected or None
        else:
            return None
    return node


def first_key(record: dict[str, Any], candidates: Sequence[str]) -> Any:
    """Return the first non-empty value for any candidate path."""
    for candidate in candidates:
        value = dig(record, candidate)
        if value not in (None, "", [], {}):
            return value
    # Case-insensitive flat fallback for keys we did not anticipate.
    lowered = {str(k).lower(): v for k, v in record.items()}
    for candidate in candidates:
        value = lowered.get(candidate.split(".")[-1].lower())
        if value not in (None, "", [], {}):
            return value
    return None


def flatten_scalar(value: Any) -> str:
    """Coerce a JSON value into display text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        for key in ("name", "title", "label", "value", "text", "city", "formatted"):
            if key in value:
                inner = flatten_scalar(value[key])
                if inner:
                    return inner
        return ", ".join(
            part for part in (flatten_scalar(v) for v in value.values() if isinstance(v, (str, int))) if part
        )
    if isinstance(value, list):
        return ", ".join(part for part in (flatten_scalar(v) for v in value) if part)
    return str(value)


def looks_like_job_list(node: Any) -> bool:
    if not isinstance(node, list) or not node:
        return False
    first = node[0]
    if not isinstance(first, dict):
        return False
    keys = {str(k).lower() for k in first.keys()}
    if not (keys & TITLE_HINTS):
        return False
    return bool(keys & _JOB_FIELD_KEYS)


def discover_item_path(payload: Any, max_depth: int = 7, budget: int = 4000) -> tuple[list, str]:
    """Structural search for the job array inside an unknown JSON payload."""
    best: list = []
    best_path = ""
    seen = 0
    stack: list[tuple[Any, str, int]] = [(payload, "", 0)]

    while stack and seen < budget:
        node, path, depth = stack.pop()
        seen += 1
        if depth > max_depth:
            continue
        if looks_like_job_list(node):
            if len(node) > len(best):
                best, best_path = node, path
            stack.extend((entry, f"{path}.{i}" if path else str(i), depth + 1) for i, entry in enumerate(node))
            continue
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(value, (dict, list)):
                    continue
                if _NON_JOB_KEY_RE.search(str(key)):
                    continue
                child = f"{path}.{key}" if path else str(key)
                stack.append((value, child, depth + 1))
        elif isinstance(node, list):
            for index, entry in enumerate(node[:50]):
                if isinstance(entry, (dict, list)):
                    child = f"{path}.{index}" if path else str(index)
                    stack.append((entry, child, depth + 1))
    return best, best_path


def find_items(payload: Any, paths: Iterable[str]) -> tuple[list, str]:
    """Try configured item paths, then fall back to discovery."""
    for path in paths:
        node = dig(payload, path)
        if looks_like_job_list(node):
            return node, path
        if isinstance(node, list) and node and isinstance(node[0], dict):
            return node, path
    return discover_item_path(payload)


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------


def soup_of(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - lxml missing fallback
        return BeautifulSoup(html, "html.parser")


def pick_first(nodes: Sequence[Any], selectors: Sequence[str]) -> Any:
    """Find the first element matching the first selector that hits anything."""
    for selector in selectors:
        try:
            found = nodes[0].select_one(selector) if isinstance(nodes, list) else nodes.select_one(selector)
        except Exception:
            continue
        if found is not None:
            return found
    return None


def css_first(root: Any, selectors: Sequence[str]) -> Any:
    if root is None:
        return None
    for selector in selectors:
        try:
            found = root.select_one(selector)
        except Exception:
            continue
        if found is not None:
            return found
    return None


def css_all(root: Any, selectors: Sequence[str]) -> list:
    if root is None:
        return []
    for selector in selectors:
        try:
            found = root.select(selector)
        except Exception:
            continue
        if found:
            return list(found)
    return []


def node_text(root: Any, selectors: Sequence[str]) -> str:
    node = css_first(root, selectors)
    if node is None:
        return ""
    return node.get_text(" ", strip=True)


def node_attr(root: Any, selectors: Sequence[str], attr: str) -> str:
    node = css_first(root, selectors)
    if node is None:
        return ""
    value = node.get(attr) or ""
    if isinstance(value, list):
        return value[0] if value else ""
    return str(value)


# --------------------------------------------------------------------------
# Client-side framework payloads
# --------------------------------------------------------------------------

_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I
)
_APP_STATE_RE = re.compile(
    r'<script[^>]*>\s*window\.(__PRELOADED_STATE__|__INITIAL_STATE__|__APP_DATA__)\s*=\s*(\{.*?\})\s*;?\s*</script>',
    re.S,
)
_JSON_SCRIPT_RE = re.compile(
    r'<script[^>]+type="application/(?:ld\+)?json"[^>]*>(.*?)</script>', re.S | re.I
)


def extract_embedded_payloads(html: str) -> list[Any]:
    """Every JSON blob a page ships for its client-side renderer."""
    payloads: list[Any] = []
    consumed: list[tuple[int, int]] = []
    # ``__NEXT_DATA__`` and preloaded-state scripts are themselves served with
    # ``type="application/json"``, so the generic script pass below would parse
    # the very same blob a second time and make callers scan it twice.
    for pattern, group in ((_NEXT_DATA_RE, 1), (_APP_STATE_RE, 2)):
        for match in pattern.finditer(html):
            parsed = _loads(match.group(group))
            if parsed is not None:
                payloads.append(parsed)
                consumed.append(match.span())
    for match in _JSON_SCRIPT_RE.finditer(html):
        if any(start <= match.start() < end for start, end in consumed):
            continue
        parsed = _loads(match.group(1))
        if isinstance(parsed, (dict, list)):
            payloads.append(parsed)
    return payloads


def _loads(raw: str) -> Any:
    raw = raw.strip()
    if not raw or raw[0] not in "[{":
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        try:
            return json.loads(raw.replace("undefined", "null"))
        except json.JSONDecodeError:
            return None


def find_jobs_in_html(html: str, paths: Iterable[str] = ()) -> tuple[list, str]:
    """Locate the job array inside any embedded payload of an HTML page.

    Configured item paths are honoured first, so a portal whose payload layout
    is known (e.g. a ``react-query`` dehydrated cache) is not re-discovered
    structurally on every run; discovery stays the fallback for payloads that
    drift or were never mapped.
    """
    wanted = [path for path in paths if path]
    for index, payload in enumerate(extract_embedded_payloads(html)):
        items, path = find_items(payload, wanted)
        if items:
            return items, f"embedded[{index}].{path}"
    return [], ""


def maybe_json(text: str) -> Any:
    """Parse a response body as JSON, or return ``None`` if it is not JSON.

    Used to tell a real API response apart from an HTML challenge page served
    with HTTP 200 — a common Cloudflare/bot-wall pattern.
    """
    if not text:
        return None
    stripped = text.lstrip()
    if not stripped or stripped[0] not in "[{":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def html_to_description(html_fragment: str | None) -> str:
    return strip_html(html_fragment or "")


__all__ = [
    "COMPANY_HINTS",
    "DEFAULT_FIELD_KEYS",
    "TITLE_HINTS",
    "css_all",
    "css_first",
    "dig",
    "discover_item_path",
    "extract_embedded_payloads",
    "find_items",
    "find_jobs_in_html",
    "first_key",
    "flatten_scalar",
    "html_to_description",
    "looks_like_job_list",
    "maybe_json",
    "node_attr",
    "node_text",
    "soup_of",
]
