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
    Both upload surfaces (the stdlib dashboard and the FastAPI platform) pass
    ``False`` so a new CV is the only source of titles, skills, and keywords; a
    sparse or off-domain CV must never inherit the previously saved profile's
    data. ``True`` (the default) exists for callers that deliberately want the
    template kept as a starting point.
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
        if not hits:
            continue
        # A lone ambiguous token is not evidence of the skill: "Central Java"
        # must not invent a software-engineering group out of the island name.
        # Such a term only counts once an unambiguous companion term (or a
        # second ambiguous one) shows up in the same group.
        unambiguous = [t for t in hits if normalize(t) not in _AMBIGUOUS_TERMS]
        if not unambiguous and len(hits) < 2:
            continue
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
    draft["languages"] = _guess_languages(
        text, template, fallback=fallback_to_template
    )
    work_modes = _guess_work_modes(text)
    draft["work_modes"] = (
        work_modes
        if work_modes or not fallback_to_template
        else list(template.get("work_modes") or ["onsite"])
    )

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
# Boilerplate that a CV puts above the name ("Curriculum Vitae", "Professional
# Summary", …). Without this guard the first capitalised 2–4 word line wins and
# the candidate ends up called "Work Experience".
_NAME_STOPWORDS = frozenset(
    {
        "curriculum", "vitae", "resume", "cv", "profile", "biodata", "bio",
        "daftar", "riwayat", "hidup", "summary", "ringkasan", "objective",
        "about", "tentang", "experience", "pengalaman", "education",
        "pendidikan", "skill", "skills", "keahlian", "kemampuan", "work",
        "employment", "personal", "pribadi", "contact", "kontak", "home",
        "address", "alamat", "reference", "references", "referees", "project",
        "projects", "certification", "certifications", "sertifikasi", "award",
        "awards", "training", "pelatihan", "language", "languages", "bahasa",
        "professional", "technical", "title", "position", "career", "karier",
    }
)


# Common job-title words (ID + EN). A headline often has no "|" at all, so the
# fallback recognises a line that reads like a role instead of contact details.
_ROLE_WORDS = frozenset(
    {
        "staff", "officer", "admin", "administrator", "administrasi",
        "administration", "specialist", "spesialis", "analyst", "analis",
        "engineer", "developer", "programmer", "designer", "desainer",
        "manager", "supervisor", "spv", "koordinator", "coordinator",
        "consultant", "konsultan", "assistant", "asisten", "executive",
        "accountant", "akuntan", "finance", "keuangan", "marketing", "sales",
        "operator", "technician", "teknisi", "drafter", "intern", "magang",
        "logistics", "logistik", "shipping", "warehouse", "gudang",
        "purchasing", "procurement", "customer", "service", "sekretaris",
        "secretary", "receptionist", "resepsionis", "kasir", "cashier",
        "hrd", "hr", "recruiter", "teacher", "guru", "nurse", "perawat",
        "writer", "penulis", "editor", "quality", "qc", "produksi",
        "production",
    }
)

# "Nama: Budi Santoso" / "Name - Budi Santoso": the label is not part of it.
_NAME_LABEL_RE = re.compile(r"^\s*(?:full\s+name|nama|name)\s*[:\-]\s*", re.I)
# Honorifics are never part of the name; the dotted one is only stripped when it
# is a surname *initial* ("S."), never a degree abbreviation ("S.T.").
_NAME_HONORIFIC_RE = re.compile(r"^(?:ir|drs?|drg?|prof|hj?)\.?$", re.I)
_NAME_DEGREE_RE = re.compile(r"^[A-Za-z]{1,3}(?:\.[A-Za-z]{1,3})+\.?$")


def _guess_name(text: str) -> str:
    for line in text.splitlines()[:15]:
        candidate = _NAME_LABEL_RE.sub("", line.strip())
        if not candidate or len(candidate) > 60:
            continue
        if candidate.endswith(":") or "|" in candidate:
            continue
        if any(ch.isdigit() for ch in candidate) or "@" in candidate:
            continue
        core = candidate.split()
        # Drop honorifics at either end ("Ir.", "Hj.") and trailing degrees
        # ("S.T.", "M.Sc.") before judging the shape of the name.
        while core and _NAME_HONORIFIC_RE.match(core[0]):
            core.pop(0)
        while core and _NAME_HONORIFIC_RE.match(core[-1]):
            core.pop()
        while core and _NAME_DEGREE_RE.match(core[-1]):
            core.pop()
        core = [w.strip(" ,;") for w in core]
        core = [w for w in core if w]
        if not (2 <= len(core) <= 5):
            continue
        if not all(w[:1].isupper() for w in core if w):
            continue
        lowered = [re.sub(r"[^a-z]", "", w.lower()) for w in core]
        if any(part in _NAME_STOPWORDS for part in lowered if part):
            continue
        return " ".join(core)
    return ""


def _guess_headline(text: str) -> str:
    lines = [line.strip() for line in text.splitlines()[:25]]
    # 1. A pipe-separated line is the classic headline ("Role | Role").
    for candidate in lines:
        if "|" not in candidate or not (5 < len(candidate) < 120):
            continue
        # A contact strip ("Jakarta | email | phone") or a skills list is not a
        # headline; those carry digits/@ or split into too many segments.
        if any(ch.isdigit() for ch in candidate) or "@" in candidate:
            continue
        segments = [part.strip() for part in candidate.split("|") if part.strip()]
        if not (2 <= len(segments) <= 4):
            continue
        lower = candidate.lower()
        if any(tag in lower for tag in ("http://", "https://", "www.")):
            continue
        return candidate
    # 2. Otherwise a nearby line that reads like a job title: 2–6 words, no
    #    contact noise, and at least one role keyword.
    name = _guess_name(text)
    for candidate in lines:
        if not candidate or candidate == name:
            continue
        if not (4 < len(candidate) < 100):
            continue
        if any(ch.isdigit() for ch in candidate) or "@" in candidate:
            continue
        if "|" in candidate or candidate.endswith(":"):
            continue
        if _NAME_LABEL_RE.match(candidate):
            continue
        words = candidate.split()
        if not (2 <= len(words) <= 6):
            continue
        tokens = normalize(candidate).split()
        if not (set(tokens) & _ROLE_WORDS):
            continue
        # Never mistake a section header ("WORK EXPERIENCE") for a headline.
        if all(token in _NAME_STOPWORDS for token in tokens):
            continue
        return candidate
    return ""


def _merge_year_spans(spans: list[tuple[int, int]]) -> int:
    """Total length of a set of (start, end) intervals, overlaps counted once.

    Summing the raw ranges double-counts overlapping roles ("2019–2025" plus a
    concurrent "2020–2022") and inflates the candidate's experience.
    """
    if not spans:
        return 0
    ordered = sorted(spans)
    total = 0
    cur_start, cur_end = ordered[0]
    for start, end in ordered[1:]:
        if start <= cur_end:
            cur_end = max(cur_end, end)
        else:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
    return total + (cur_end - cur_start)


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
    # Fall back to summing the year ranges (e.g. "2019-2022", "2022-sekarang"),
    # merging overlaps so a role quoted twice is only counted once.
    import datetime as _dt

    now_year = _dt.date.today().year
    spans: list[tuple[int, int]] = []
    for start, end in _RANGE_RE.findall(text):
        start_year = int(start)
        end_year = now_year if not end.isdigit() else int(end)
        if end_year >= start_year and end_year - start_year <= 15:
            spans.append((start_year, end_year))
    return float(_merge_year_spans(spans))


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


# Single tokens a CV uses far more often for something else than for the skill
# they are listed under. They must never create a skill group on their own,
# because a stray mention invents a whole competency the candidate does not
# have: "Central Java" in an Indonesian CV is an island (not the language),
# "api" is the Indonesian word for fire, "react"/"go"/"spring"/"express" are
# ordinary English words, and a lone "r"/"c" is just a letter. Group terms that
# are abbreviations of technologies ("php", "sql", "html", "git", …) stay
# unambiguous because no other reading of a CV produces them.
_AMBIGUOUS_TERMS = frozenset(
    {
        "java",
        "api",
        "node",
        "react",
        "spring",
        "express",
        "swift",
        "dart",
        "ruby",
        "rust",
        "go",
        "r",
        "c",
        "sap",
    }
)


def _term_in_text(term: str, normalized: str, tokens: set[str]) -> bool:
    needle = normalize(term)
    if not needle:
        return False
    if " " in needle:
        return f" {needle} " in f" {normalized} "
    return needle in tokens


def _title_matches(title: str, normalized: str, tokens: set[str]) -> bool:
    """Does the CV name this title? Word order must not decide it.

    A CV that writes "Export Import Staff" still names the role
    "staff export import"; requiring the exact phrase loses those titles and
    leaves the profile with only one or two coarse targets. A multi-word title
    matches when every significant token appears (order-free).
    """
    needle = normalize(title)
    if not needle:
        return False
    if f" {needle} " in f" {normalized} ":
        return True
    needle_tokens = needle.split()
    if len(needle_tokens) >= 2 and all(tok in tokens for tok in needle_tokens):
        return True
    return False


def _matched_titles(candidates: list[Any], normalized: str, tokens: set[str]) -> list[str]:
    out: list[str] = []
    for title in candidates:
        if _title_matches(str(title), normalized, tokens):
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

    # Target roles make the best portal queries: they are what the candidate is
    # looking for, phrased the way recruiters post it.
    for title in draft.get("titles_primary") or []:
        add(str(title))
        if len(keywords) >= 6:
            break
    for title in draft.get("titles_secondary") or []:
        add(str(title))
        if len(keywords) >= 6:
            break
    # Multi-word skill terms ("freight forwarding", "hs code") come before a
    # bare token: a generic word like "word" or "api" is a poor query.
    singles: list[str] = []
    for group in draft.get("skill_groups") or []:
        for term in group.get("terms") or []:
            value = str(term)
            if " " in value.strip():
                add(value)
            else:
                singles.append(value)
    for term in singles:
        add(term)
    if fallback and len(keywords) < 4:
        for keyword in template.get("keywords") or []:
            add(str(keyword))
    return keywords[:10]


def _guess_languages(
    text: str, template: dict[str, Any], *, fallback: bool = True
) -> list[str]:
    normalized = normalize(text)
    found = [
        label
        for label, hints in _LANGUAGE_HINTS.items()
        if any(h in normalized for h in hints)
    ]
    if found:
        return found
    if fallback:
        return list(template.get("languages") or ["Bahasa Indonesia (native)"])
    # A CV that names no language must not inherit the template's defaults: the
    # platform flow (fallback disabled) keeps the profile derived from the CV.
    return []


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
