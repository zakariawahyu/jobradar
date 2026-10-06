"""Turn an uploaded CV into a structured profile draft.

The real work is done by ``pypdf`` when it is installed. Where it is not
(offline machines, locked-down environments) a small stdlib extractor walks the
PDF content streams directly and decompresses them with :mod:`zlib`; it copes
with the common case of a digitally generated CV and returns less on scanned
documents.

Extraction is only half of it. :func:`draft_profile` maps the raw text onto the
shape ``config/profile.yaml`` expects, using the bundled profile as a template
and keeping only the skill groups / titles / sectors whose terms actually occur
in the CV. Nothing here is authoritative: the wizard always shows the draft and
lets the user correct it before a crawl runs.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path
from typing import Any

from jobradar.textutil import normalize

try:  # pragma: no cover - depends on the host environment
    from pypdf import PdfReader

    HAS_PYPDF = True
except ImportError:  # pragma: no cover - exercised where pypdf is absent
    PdfReader = None  # type: ignore[assignment]
    HAS_PYPDF = False


class CvParseError(ValueError):
    """Raised when a CV cannot be read at all."""


# --------------------------------------------------------------------------
# PDF text extraction
# --------------------------------------------------------------------------
def extract_text(data: bytes, *, max_chars: int = 200_000) -> str:
    """Return the plain text of a PDF (or of already-plain text).

    Tries pypdf first, then a stdlib content-stream scan. Raises
    :class:`CvParseError` only when neither path yields anything.
    """
    if not data:
        raise CvParseError("file kosong")
    if not data.startswith(b"%PDF"):
        # A .txt / pasted CV: the bytes are already the text.
        return _decode(data)[:max_chars]

    text = ""
    if HAS_PYPDF:
        text = _extract_with_pypdf(data)
    if not text.strip():
        text = _extract_stdlib(data)
    text = text.strip()
    if not text:
        raise CvParseError(
            "teks tidak bisa dibaca (mungkin PDF hasil scan). "
            "Tempel isi CV sebagai teks sebagai gantinya."
        )
    return text[:max_chars]


def _extract_with_pypdf(data: bytes) -> str:
    import io

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception:  # noqa: BLE001 - any malformed PDF falls back to stdlib
        return ""
    return "\n".join(pages)


def _extract_stdlib(data: bytes) -> str:
    """Best-effort text recovery straight from the PDF byte stream."""
    chunks: list[str] = []
    for raw in _iter_streams(data):
        payload = _inflate(raw)
        if payload is None:
            payload = raw
        if b"Tj" not in payload and b"TJ" not in payload:
            continue
        chunks.append(_content_stream_text(payload))
    return "\n".join(part for part in chunks if part.strip())


_STREAM_RE = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)


def _iter_streams(data: bytes) -> list[bytes]:
    return _STREAM_RE.findall(data)


def _inflate(raw: bytes) -> bytes | None:
    for candidate in (raw, raw.strip(b"\r\n")):
        try:
            return zlib.decompress(candidate)
        except zlib.error:
            continue
        except Exception:  # noqa: BLE001
            continue
    return None


_STR_TOKEN_RE = re.compile(r"\((?:[^()\\]|\\.)*\)|<[0-9A-Fa-f\s]+>")
_TEXT_OP_RE = re.compile(r"(\[?[^\]]*?\]?\s*(?:Tj|TJ|'|\"))", re.DOTALL)


def _content_stream_text(payload: bytes) -> str:
    try:
        content = payload.decode("latin-1")
    except Exception:  # noqa: BLE001
        return ""
    pieces: list[str] = []
    for match in _TEXT_OP_RE.finditer(content):
        fragment = match.group(1)
        for token in _STR_TOKEN_RE.findall(fragment):
            pieces.append(_decode_token(token))
    joined = "".join(pieces)
    # PDF content streams rarely carry spaces between runs; collapse the noise.
    joined = re.sub(r"[ \t]{2,}", " ", joined)
    return _fix_font_offset(joined)


def _fix_font_offset(text: str) -> str:
    """Undo the constant code offset used by subset fonts without a ToUnicode map.

    Many generators assign glyph codes that are simply ``ord(char) - 29`` (or a
    similar constant) and omit the character map entirely. The encoded text is
    full of stray control characters where spaces should be; recovering the
    offset from the most common such character turns the stream back into
    readable prose. Text that is already plain is returned untouched.
    """
    controls = [c for c in text if ord(c) < 0x20 and c not in "\n\r\t"]
    if len(controls) < max(4, int(len(text) * 0.03)):
        return text
    from collections import Counter

    common, _count = Counter(controls).most_common(1)[0]
    shift = 0x20 - ord(common)
    if shift <= 0 or shift > 64:
        return text
    out = []
    for ch in text:
        if ch in "\n\r\t":
            out.append(ch)
            continue
        code = ord(ch) + shift
        out.append(chr(code) if 0x20 <= code <= 0x7E else ch)
    return "".join(out)


def _decode_token(token: str) -> str:
    if token.startswith("<"):
        hex_digits = re.sub(r"\s+", "", token[1:-1])
        if len(hex_digits) % 2:
            hex_digits += "0"
        try:
            raw = bytes.fromhex(hex_digits)
        except ValueError:
            return ""
        # Hex strings in text objects are usually UTF-16BE.
        try:
            return raw.decode("utf-16-be")
        except UnicodeDecodeError:
            return raw.decode("latin-1", "ignore")
    body = token[1:-1]
    body = (
        body.replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\(", "(")
        .replace("\\)", ")")
        .replace("\\\\", "\\")
    )
    body = re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), body)
    return body


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "ignore")


# --------------------------------------------------------------------------
# CV -> profile draft
# --------------------------------------------------------------------------
_YEARS_RE = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:tahun|thn\b|th\b|years?|yrs?)", re.IGNORECASE
)
_RANGE_RE = re.compile(
    r"(20\d{2})\s*(?:-|–|—|s/d|s\.d\.|to|hingga)\s*(20\d{2}|sekarang|now|present|saat ini)",
    re.IGNORECASE,
)
_LANGUAGE_HINTS = {
    "Bahasa Indonesia (native)": ("bahasa indonesia", "indonesia"),
    "English (professional)": ("english", "bahasa inggris", "inggris"),
    "Mandarin": ("mandarin", "chinese", "中文"),
    "Japanese": ("japanese", "bahasa jepang", "jepang"),
}


def draft_profile(
    text: str,
    template: dict[str, Any] | None = None,
    *,
    fallback_to_template: bool = True,
) -> dict[str, Any]:
    """Build a profile draft from CV text, using ``template`` for the rest.

    ``template`` supplies weights, sectors, and the freshness curve that do not
    appear in a CV, and acts as a vocabulary for matching job titles and skills.

    ``fallback_to_template`` controls what happens when the CV matches nothing.
    The CLI single-user flow (``True``, the default) keeps the caller's existing
    profile as a fallback. The multi-user platform passes ``False`` so a sparse
    or off-domain CV never inherits someone else's titles, skills, or keywords.
    """
    template = dict(template or {})
    normalized = normalize(text)
    tokens = set(normalized.split())

    draft: dict[str, Any] = {}

    # The CV is the source of truth for identity; the template only fills gaps.
    draft["name"] = _guess_name(text) or template.get("name") or ""
    draft["headline"] = _guess_headline(text) or template.get("headline") or ""

    years = _guess_years(text)
    if years <= 0:
        years = float(template.get("years_experience") or 0)
    draft["years_experience"] = round(years, 1)
    draft["seniority"] = _seniority_for(years, template.get("seniority"))

    # Skill groups: keep the groups whose terms appear, and only those terms.
    matched_groups: list[dict[str, Any]] = []
    for group in template.get("skill_groups") or []:
        terms = [str(t) for t in group.get("terms", [])]
        hits = [t for t in terms if _term_in_text(t, normalized, tokens)]
        if hits:
            matched_groups.append(
                {
                    "name": group.get("name", "skill"),
                    "weight": float(group.get("weight", 1.0)),
                    "terms": hits,
                }
            )
    draft["skill_groups"] = (
        matched_groups
        if matched_groups or not fallback_to_template
        else list(template.get("skill_groups") or [])
    )

    # Titles: prefer the ones actually named in the CV.
    primary = _matched_titles(template.get("titles_primary") or [], normalized, tokens)
    secondary = _matched_titles(template.get("titles_secondary") or [], normalized, tokens)
    draft["titles_primary"] = (
        primary
        if primary or not fallback_to_template
        else list(template.get("titles_primary") or [])
    )
    draft["titles_secondary"] = (
        secondary
        if secondary or not fallback_to_template
        else list(template.get("titles_secondary") or [])
    )
    draft["titles_exclude"] = list(template.get("titles_exclude") or [])

    draft["sector_high"] = list(template.get("sector_high") or [])
    draft["sector_mid"] = list(template.get("sector_mid") or [])
    draft["sector_low"] = list(template.get("sector_low") or [])

    draft["keywords"] = _guess_keywords(
        text, draft, template, fallback=fallback_to_template
    )
    draft["languages"] = _guess_languages(text, template)
    draft["work_modes"] = _guess_work_modes(text) or list(template.get("work_modes") or ["onsite"])

    draft["center"] = template.get("center") or {
        "label": "",
        "lat": -6.2430,
        "lon": 106.8680,
        "radius_km": 12.0,
    }
    draft["weights"] = template.get("weights") or {}
    draft["freshness_curve"] = template.get("freshness_curve") or [
        [3, 1.0],
        [7, 0.9],
        [14, 0.75],
        [30, 0.55],
        [60, 0.35],
        [9999, 0.15],
    ]
    draft["score_floor"] = float(template.get("score_floor") or 0.0)

    notes = [str(n) for n in template.get("notes") or []][:2]
    notes.append("Profil ini dibuat otomatis dari CV — periksa judul, skill, dan keyword sebelum crawl.")
    draft["notes"] = notes
    return draft


def validate_profile(data: dict[str, Any] | None) -> list[dict[str, str]]:
    """Return a list of ``{level, field, message}`` issues (empty = fine)."""
    data = data or {}
    issues: list[dict[str, str]] = []

    def warn(field: str, message: str, level: str = "warn") -> None:
        issues.append({"level": level, "field": field, "message": message})

    if not str(data.get("name") or "").strip():
        warn("name", "Nama kandidat masih kosong.", "error")
    if not str(data.get("headline") or "").strip():
        warn("headline", "Headline belum diisi (ringkasan singkat posisi/keahlian).", "error")
    if not data.get("titles_primary"):
        warn("titles_primary", "Belum ada judul target utama.", "error")
    if not data.get("keywords"):
        warn("keywords", "Belum ada keyword pencarian.", "error")
    if not data.get("skill_groups"):
        warn("skill_groups", "Belum ada kelompok skill; skor skill akan netral.")
    if not data.get("titles_exclude"):
        warn("titles_exclude", "Daftar judul yang dikecualikan kosong (opsional).")

    try:
        years = float(data.get("years_experience") or 0)
        if years <= 0:
            warn("years_experience", "Pengalaman 0 tahun; skor level akan netral.")
        elif years > 50:
            warn("years_experience", "Pengalaman di luar batas wajar.")
    except (TypeError, ValueError):
        warn("years_experience", "Pengalaman bukan angka.", "error")

    center = data.get("center") or {}
    try:
        lat = float(center.get("lat"))
        lon = float(center.get("lon"))
        if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
            warn("center", "Koordinat titik pusat di luar rentang yang valid.", "error")
    except (TypeError, ValueError):
        warn("center", "Koordinat titik pusat tidak valid.", "error")
    try:
        radius = float(center.get("radius_km"))
        if radius <= 0 or radius > 150:
            warn("center.radius_km", "Radius harus di antara 1 dan 150 km.")
    except (TypeError, ValueError):
        warn("center.radius_km", "Radius bukan angka.", "error")

    return issues


# --------------------------------------------------------------------------
# Heuristics
# --------------------------------------------------------------------------
def _guess_name(text: str) -> str:
    for line in text.splitlines()[:12]:
        candidate = line.strip()
        if not candidate or len(candidate) > 60:
            continue
        if any(ch.isdigit() for ch in candidate) or "@" in candidate:
            continue
        words = candidate.split()
        if 2 <= len(words) <= 4 and all(w[:1].isupper() for w in words if w):
            return candidate
    return ""


def _guess_headline(text: str) -> str:
    for line in text.splitlines()[:20]:
        candidate = line.strip()
        if "|" in candidate and 5 < len(candidate) < 120:
            return candidate
    return ""


def _guess_years(text: str) -> float:
    best = 0.0
    for match in _YEARS_RE.finditer(text):
        try:
            value = float(match.group(1))
        except ValueError:
            continue
        if 0 < value <= 40:
            best = max(best, value)
    if best:
        return best
    # Sum the year ranges as a fallback (e.g. "2019-2022", "2022-sekarang").
    import datetime as _dt

    now_year = _dt.date.today().year
    total = 0
    for start, end in _RANGE_RE.findall(text):
        start_year = int(start)
        end_year = now_year if not end.isdigit() else int(end)
        if end_year >= start_year and end_year - start_year <= 15:
            total += end_year - start_year
    return float(total)


def _seniority_for(years: float, fallback: Any) -> str:
    if years <= 0:
        return str(fallback or "mid")
    if years < 1:
        return "entry"
    if years < 3:
        return "junior"
    if years < 6:
        return "mid"
    return "senior"


def _term_in_text(term: str, normalized: str, tokens: set[str]) -> bool:
    needle = normalize(term)
    if not needle:
        return False
    if " " in needle:
        return f" {needle} " in f" {normalized} "
    return needle in tokens


def _matched_titles(candidates: list[Any], normalized: str, tokens: set[str]) -> list[str]:
    out: list[str] = []
    for title in candidates:
        if _term_in_text(str(title), normalized, tokens):
            out.append(str(title))
    return out


def _guess_keywords(
    text: str,
    draft: dict[str, Any],
    template: dict[str, Any],
    *,
    fallback: bool = True,
) -> list[str]:
    keywords: list[str] = []

    def add(value: str) -> None:
        value = value.strip().lower()
        if value and value not in keywords and len(value) <= 40:
            keywords.append(value)

    for group in draft.get("skill_groups") or []:
        for term in group.get("terms") or []:
            add(str(term))
        if len(keywords) >= 8:
            break
    for title in draft.get("titles_primary") or []:
        add(str(title))
        if len(keywords) >= 10:
            break
    if fallback and len(keywords) < 4:
        for keyword in template.get("keywords") or []:
            add(str(keyword))
    return keywords[:10]


def _guess_languages(text: str, template: dict[str, Any]) -> list[str]:
    normalized = normalize(text)
    found = [
        label
        for label, hints in _LANGUAGE_HINTS.items()
        if any(h in normalized for h in hints)
    ]
    return found or list(template.get("languages") or ["Bahasa Indonesia (native)"])


def _guess_work_modes(text: str) -> list[str]:
    normalized = normalize(text)
    modes: list[str] = []
    if any(token in normalized for token in ("remote", "wfh", "work from home", "jarak jauh")):
        modes.append("remote")
    if "hybrid" in normalized or "hibrida" in normalized:
        modes.append("hybrid")
    if any(token in normalized for token in ("onsite", "on site", "wfo", "di kantor")):
        modes.append("onsite")
    return modes


def extract_text_from_file(path: str | Path) -> str:
    return extract_text(Path(path).read_bytes())


__all__ = [
    "CvParseError",
    "HAS_PYPDF",
    "draft_profile",
    "extract_text",
    "extract_text_from_file",
    "validate_profile",
]
