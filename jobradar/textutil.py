"""Text normalization and extraction helpers.

Kept dependency-optional: uses ``rapidfuzz`` when available and silently
degrades to :mod:`difflib` otherwise, so the project never hard-fails on a
missing optional package.
"""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import date, datetime, timezone

try:  # pragma: no cover - optional acceleration
    from rapidfuzz import fuzz as _fuzz

    def ratio(a: str, b: str) -> float:
        return float(_fuzz.ratio(a, b))

    def partial_ratio(a: str, b: str) -> float:
        return float(_fuzz.partial_ratio(a, b))

    def token_set_ratio(a: str, b: str) -> float:
        return float(_fuzz.token_set_ratio(a, b))

    HAS_RAPIDFUZZ = True
except ImportError:  # pragma: no cover - fallback path
    from difflib import SequenceMatcher

    HAS_RAPIDFUZZ = False

    def ratio(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b).ratio() * 100.0

    def partial_ratio(a: str, b: str) -> float:
        if not a or not b:
            return 0.0
        short, long = (a, b) if len(a) <= len(b) else (b, a)
        if short in long:
            return 100.0
        best = 0.0
        span = len(short)
        for i in range(0, max(1, len(long) - span + 1)):
            best = max(best, ratio(short, long[i : i + span]))
        return min(100.0, best)

    def token_set_ratio(a: str, b: str) -> float:
        sa, sb = set(a.split()), set(b.split())
        if not sa or not sb:
            return 0.0
        inter = " ".join(sorted(sa & sb))
        only_a = " ".join(sorted(sa - sb))
        only_b = " ".join(sorted(sb - sa))
        parts = [ratio(inter, inter + " " + only_a), ratio(inter, inter + " " + only_b)]
        return min(100.0, max(parts))


# --------------------------------------------------------------------------
# Normalization
# --------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]{0,400}>")
_SCRIPT_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.I | re.S)
_BREAK_RE = re.compile(r"<(?:br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>", re.I)
_WS_RE = re.compile(r"[ \t\u00a0\u200b]+")
_NL_RE = re.compile(r"\n\s*\n\s*\n+")
_NONALNUM_RE = re.compile(r"[^a-z0-9]+")


def strip_html(value: str | None) -> str:
    """Convert an HTML fragment to readable plain text."""
    if not value:
        return ""
    text = _SCRIPT_RE.sub(" ", value)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _NL_RE.sub("\n\n", text).strip()


def normalize(value: str | None) -> str:
    """Lowercase, de-accent, and reduce to a space separated token string.

    >>> normalize("  Tebet, Jakarta Selatan ")
    'tebet jakarta selatan'
    """
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = _NONALNUM_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokenize(value: str | None) -> list[str]:
    return normalize(value).split()


def truncate(value: str, limit: int) -> str:
    value = (value or "").strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "\u2026"


# --------------------------------------------------------------------------
# Extraction
# --------------------------------------------------------------------------

_YEARS_CTX_RE = re.compile(
    r"(?:pengalaman|experience|min(?:imal|imum|imum)?\.?|at\s+least|diutamakan)"
    r"[^0-9\n]{0,30}?(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:tahun|thn|th\b|years?|yrs?)",
    re.I,
)
_YEARS_ANY_RE = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:-\s*(\d{1,2})\s*)?(?:tahun|thn\b|years?|yrs?)", re.I
)


def extract_years_experience(text: str | None) -> float | None:
    """Best-effort detection of the minimum years of experience asked for."""
    if not text:
        return None
    lowered = text.lower()
    for match in _YEARS_CTX_RE.finditer(lowered):
        try:
            return float(match.group(1))
        except (TypeError, ValueError):
            continue
    values: list[float] = []
    for match in _YEARS_ANY_RE.finditer(lowered):
        try:
            candidate = float(match.group(1))
        except (TypeError, ValueError):
            continue
        if 0 < candidate <= 20:
            values.append(candidate)
    return min(values) if values else None


_AGO_RE = re.compile(
    r"(\d+)\s*(menit|jam|hari|minggu|bulan|tahun|minute|min|hour|day|week|month|year)s?"
    r"\s*(?:yang\s+)?(?:lalu|ago)",
    re.I,
)
_UNIT_DAYS = {
    "menit": 1 / 1440,
    "minute": 1 / 1440,
    "min": 1 / 1440,
    "jam": 1 / 24,
    "hour": 1 / 24,
    "hari": 1.0,
    "day": 1.0,
    "minggu": 7.0,
    "week": 7.0,
    "bulan": 30.0,
    "month": 30.0,
    "tahun": 365.0,
    "year": 365.0,
}
_FRESH_TOKENS = ("baru saja", "just posted", "hari ini", "today", "new", "baru")
_YESTERDAY_TOKENS = ("kemarin", "yesterday")


def parse_age_days(value: str | None, now: datetime | None = None) -> float | None:
    """Parse a relative ("3 hari yang lalu") or absolute date into days ago."""
    if not value:
        return None
    lowered = str(value).strip().lower()
    if not lowered:
        return None
    for match in _AGO_RE.finditer(lowered):
        amount = float(match.group(1))
        unit = match.group(2).lower()
        return round(amount * _UNIT_DAYS.get(unit, 1.0), 3)
    for token in _FRESH_TOKENS:
        if token in lowered:
            return 0.25
    for token in _YESTERDAY_TOKENS:
        if token in lowered:
            return 1.0
    parsed = _parse_absolute(lowered)
    if parsed is not None:
        ref = now or datetime.now(timezone.utc)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, round((ref - parsed).total_seconds() / 86400.0, 3))
    return None


def _parse_absolute(value: str) -> datetime | None:
    candidate = value.strip()
    if len(candidate) >= 10 and candidate[4] == "-" and candidate[7] == "-":
        # The caller lowercases the input, so the UTC suffix arrives as "z".
        # Normalise both cases before handing it to ``fromisoformat``.
        iso = candidate.replace("Z", "+00:00").replace("z", "+00:00")
        try:
            return datetime.fromisoformat(iso)
        except ValueError:
            pass
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(candidate[: len(fmt) + 6].strip(), fmt)
        except ValueError:
            continue
    return None


_REMOTE_TOKENS = (
    "remote",
    "fully remote",
    "remote work",
    "work from home",
    "wfh",
    "kerja jarak jauh",
    "kerja dari rumah",
    "bekerja dari rumah",
    "dari rumah",
)
_HYBRID_TOKENS = ("hybrid", "hibrida", "2 days wfo", "partial remote")
_ONSITE_TOKENS = (
    "on-site",
    "onsite",
    "on site",
    "wfo",
    "work from office",
    "di kantor",
    "dari kantor",
    "tatap muka",
)


def detect_work_mode(text: str | None) -> str:
    """Classify how the role is worked: ``remote``, ``hybrid`` or ``onsite``.

    An ad that mentions both home and office days (or says "hybrid" outright) is
    hybrid, not fully remote: taking whichever token happens to come first in the
    vocabulary made a "3 hari WFO, 2 hari WFH" posting look fully remote. Remote
    matters beyond the label — it is the only mode exempt from the radius filter
    when a posting's location cannot be resolved.
    """
    if not text:
        return ""
    lowered = text.lower()
    remote = any(token in lowered for token in _REMOTE_TOKENS)
    onsite = any(token in lowered for token in _ONSITE_TOKENS)
    if any(token in lowered for token in _HYBRID_TOKENS) or (remote and onsite):
        return "hybrid"
    if remote:
        return "remote"
    if onsite:
        return "onsite"
    return ""


__all__ = [
    "HAS_RAPIDFUZZ",
    "detect_work_mode",
    "extract_years_experience",
    "normalize",
    "parse_age_days",
    "partial_ratio",
    "ratio",
    "strip_html",
    "token_set_ratio",
    "tokenize",
    "truncate",
]
