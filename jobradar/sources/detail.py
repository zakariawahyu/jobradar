"""Description extraction from a job's *detail* page.

List endpoints are cheap but terse: most portals return a title, company, and
location on the search page and leave the body of the posting for the detail
page. That body is exactly what the ``skills`` and ``sector`` components of the
ranker need, so the enrichment pass fetches the detail page for the top-N
postings and lifts the description out of it.

There is no single shape to rely on here either, so extraction is layered and
tolerant, in this order:

1. **CSS selectors** — configured ``detail.selectors`` first, then a built-in
   list of common containers. The longest match wins, which sidesteps cookie
   banners and one-line teasers.
2. **Embedded JSON** — client-rendered pages ship the posting inside
   ``__NEXT_DATA__`` / state blobs; configured ``detail.json_paths`` are tried
   first, then the record is located structurally by its ``source_id``.
3. **Meta tags** — ``og:description`` and friends, a final cheap fallback.

Every layer returns plain, whitespace-collapsed text; an empty result means
"nothing usable found", never an exception.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from jobradar.textutil import strip_html
from jobradar.sources.extract import (
    DEFAULT_FIELD_KEYS,
    dig,
    extract_embedded_payloads,
    first_key,
    flatten_scalar,
    maybe_json,
    soup_of,
)

MAX_DESCRIPTION_CHARS = 6000
# Below this the "description" is a teaser, not the posting body, so the
# extractor keeps looking for a richer source.
MIN_USEFUL_CHARS = 80

# Common containers, most specific first. A broad ``[class*='description']``
# closes the list because it also matches unrelated copy (cookie notices); the
# length comparison below keeps those from winning.
DEFAULT_DETAIL_SELECTORS: tuple[str, ...] = (
    ".job-description",
    ".jobDescription",
    "[class*='job-description']",
    "[class*='jobDescription']",
    "[class*='job-detail']",
    "[class*='jobDetail']",
    "[data-testid*='description']",
    "[data-qa*='description']",
    "[data-automation*='jobAd']",
    "[class*='vacancy-detail']",
    "#job-description",
    ".jobdesc",
    ".job-desc",
    "section[class*='description']",
    "article",
    "div[class*='description']",
)

DEFAULT_DETAIL_META: tuple[str, ...] = ("og:description", "description", "twitter:description")

_WS_RE = re.compile(r"\s{2,}")
_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I)
_META_NAME_RE = re.compile(r"\b(?:name|property)=[\"']([^\"']+)[\"']", re.I)
_META_CONTENT_RE = re.compile(r"\bcontent=[\"']([^\"']*)[\"']", re.I)


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", strip_html(text or "")).strip()


def meta_content(html: str, names: Iterable[str]) -> str:
    """Return the ``content`` of the first meta tag matching ``names``.

    Attribute order is not guaranteed in real pages, so each tag is scanned for
    ``name``/``property`` and ``content`` independently.
    """
    wanted = {str(n).lower() for n in names if n}
    if not html or not wanted:
        return ""
    for tag in _META_TAG_RE.findall(html):
        name = _META_NAME_RE.search(tag)
        if name is None or name.group(1).lower() not in wanted:
            continue
        content = _META_CONTENT_RE.search(tag)
        if content and content.group(1).strip():
            return _clean(content.group(1))
    return ""


def _from_selectors(html: str, selectors: Sequence[str]) -> str:
    soup = soup_of(html)
    best = ""
    for selector in selectors:
        try:
            nodes = soup.select(selector)
        except Exception:  # noqa: BLE001 - a bad selector must not stop the pass
            continue
        for node in nodes:
            candidate = _clean(node.get_text(" ", strip=True))
            if len(candidate) > len(best):
                best = candidate
    return best


def _description_paths(json_paths: Sequence[str]) -> list[str]:
    """Configured paths first, then the field-key vocabulary as a fallback."""
    candidates = [str(p) for p in json_paths if p]
    candidates.extend(DEFAULT_FIELD_KEYS["description"])
    return candidates


def _record_id(record: dict[str, Any]) -> str:
    return flatten_scalar(first_key(record, DEFAULT_FIELD_KEYS["id"]))


_WALK_BUDGET = 20_000


def _iter_records(node: Any, record_id: str) -> Iterable[dict[str, Any]]:
    """Yield every job-shaped dict in a payload, filtered by ``record_id``.

    A posting can sit at the top of the payload, deep inside a nested object,
    or as one element of a list; a flat walk covers all three, which structural
    list-discovery alone cannot (it only ever finds arrays).
    """
    stack = [node]
    seen = 0
    while stack and seen < _WALK_BUDGET:
        seen += 1
        current = stack.pop()
        if isinstance(current, dict):
            if first_key(current, DEFAULT_FIELD_KEYS["description"]) not in (None, "", [], {}):
                found_id = _record_id(current)
                if not record_id or found_id in ("", record_id):
                    yield current
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def _from_embedded_json(html: str, json_paths: Sequence[str], record_id: str) -> str:
    payloads: list[Any] = []
    direct = maybe_json(html)
    if direct is not None:
        # The "detail page" may simply be the API response.
        payloads.append(direct)
    payloads.extend(extract_embedded_payloads(html))

    best = ""
    # 1. Configured paths, then the generic description vocabulary.
    for payload in payloads:
        for path in _description_paths(json_paths):
            candidate = _clean(flatten_scalar(dig(payload, path)))
            if len(candidate) > len(best):
                best = candidate
        if len(best) >= MIN_USEFUL_CHARS:
            return best

    # 2. Locate the posting record itself and pull its description field. This
    #    is the reliable path when the record is nested somewhere unanticipated
    #    but still carries a real description key.
    for payload in payloads:
        for item in _iter_records(payload, record_id):
            candidate = _clean(
                flatten_scalar(first_key(item, DEFAULT_FIELD_KEYS["description"]))
            )
            if len(candidate) > len(best):
                best = candidate
        if len(best) >= MIN_USEFUL_CHARS:
            return best
    return best


def extract_description(
    html: str,
    *,
    selectors: Sequence[str] = (),
    json_paths: Sequence[str] = (),
    meta: Sequence[str] = (),
    record_id: str = "",
) -> str:
    """Best-effort posting body from a detail page (HTML or plain JSON)."""
    if not html or not html.strip():
        return ""

    # Evaluate every layer and keep the longest result. Stopping at the first
    # layer that clears the minimum is tempting but wrong: a portal can expose
    # a short teaser in a ``[class*='description']`` container while the real
    # body sits in a ``[data-automation='jobAdDetails']`` block or an embedded
    # JSON record (JobStreet does exactly this).
    candidates = (
        _from_selectors(html, list(selectors) + list(DEFAULT_DETAIL_SELECTORS)),
        _from_embedded_json(html, list(json_paths), record_id),
        meta_content(html, list(meta) + list(DEFAULT_DETAIL_META)),
    )
    best = ""
    for candidate in candidates:
        candidate = _clean(candidate)
        if len(candidate) > len(best):
            best = candidate
    return best[:MAX_DESCRIPTION_CHARS]


__all__ = [
    "DEFAULT_DETAIL_META",
    "DEFAULT_DETAIL_SELECTORS",
    "MAX_DESCRIPTION_CHARS",
    "extract_description",
    "meta_content",
]
