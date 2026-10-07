"""Ranking engine.

Every job gets six explainable sub-scores in ``[0, 1]`` which are combined with
the weights declared in ``config/profile.yaml``. The breakdown is kept on the
job so the report (and the dashboard) can explain *why* a posting ranked where
it did — which matters more than the number itself when you are deciding what
to apply to.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from jobradar.config import Profile
from jobradar.models import Job
from jobradar.textutil import normalize, partial_ratio, token_set_ratio

# Seniority vocabulary. Weight < 1 pushes a role down; > 1 is neutral-or-better.
# Scanned most-specific-first (see ``_SENIORITY_BY_LENGTH``), so a compound
# signal such as "general manager" is never shadowed by its generic part.
_SENIORITY_SIGNALS: tuple[tuple[str, float], ...] = (
    ("intern", 0.20), ("internship", 0.20), ("magang", 0.20), ("trainee", 0.45),
    ("part time", 0.55),
    ("staff", 1.0), ("officer", 1.0), ("admin", 1.0), ("administrasi", 1.0),
    ("administrator", 1.0),
    # "admin"/"administrasi"/"administrator" name a *function*, not a rank: in
    # "Manager Administrasi" the rank word wins even though the function word is
    # longer. They are only used when no rank word appears at all.
    ("specialist", 0.95), ("analyst", 0.85), ("associate", 0.85),
    ("executive", 1.05),
    ("supervisor", 0.70), ("spv", 0.70), ("coordinator", 0.90), ("leader", 0.70),
    ("asst manager", 0.55), ("assistant manager", 0.55),
    ("manager", 0.40), ("head of", 0.25), ("kepala", 0.35),
    ("general manager", 0.15), ("director", 0.10), ("gm", 0.20), ("chief", 0.15),
    # C-level titles: without the full phrase the generic "officer" wins and a
    # Chief Operating Officer scores like a back-office officer.
    ("chief executive officer", 0.15), ("chief operating officer", 0.15),
    ("chief financial officer", 0.15), ("chief technology officer", 0.15),
    ("ceo", 0.15), ("coo", 0.15), ("cfo", 0.15), ("cto", 0.15),
)

# Longest token first: "general manager" (0.15) must win over "manager" (0.40),
# which is a plain substring of it. Matching is word-boundary aware, so
# "Internal Audit" no longer reads as the "intern" signal either.
_SENIORITY_BY_LENGTH: tuple[tuple[str, float], ...] = tuple(
    sorted(_SENIORITY_SIGNALS, key=lambda item: len(item[0]), reverse=True)
)

# Function-only words: they say what the role does, not what level it sits at.
_SENIORITY_FUNCTION_ONLY = frozenset({"admin", "administrasi", "administrator"})


def _seniority_hit(token: str, title: str, tokens: set[str]) -> bool:
    """Word-boundary match that also accepts the plural form of the signal."""
    if term_hit(token, title, tokens):
        return True
    head, _, tail = token.rpartition(" ")
    return term_hit(f"{head} {tail}s" if head else f"{token}s", title, tokens)


@dataclass
class Weights:
    # Location and freshness carry more of the score than they used to: a job
    # that is close and freshly posted should beat an older, far one even when
    # the title matches slightly less well.
    title: float = 0.28
    skills: float = 0.24
    sector: float = 0.12
    location: float = 0.20
    seniority: float = 0.08
    freshness: float = 0.08

    @classmethod
    def from_dict(cls, data: dict[str, float] | None) -> "Weights":
        data = data or {}
        known = cls()
        for key in ("title", "skills", "sector", "location", "seniority", "freshness"):
            if key in data:
                setattr(known, key, float(data[key]))
        total = sum(known.as_dict().values()) or 1.0
        for key, value in known.as_dict().items():
            setattr(known, key, value / total)
        return known

    def as_dict(self) -> dict[str, float]:
        return {
            "title": self.title,
            "skills": self.skills,
            "sector": self.sector,
            "location": self.location,
            "seniority": self.seniority,
            "freshness": self.freshness,
        }


@dataclass
class Ranker:
    profile: Profile
    weights: Weights = field(default_factory=Weights)
    include_far: bool = False

    @classmethod
    def from_profile(cls, profile: Profile, *, include_far: bool = False) -> "Ranker":
        return cls(
            profile=profile,
            weights=Weights.from_dict(profile.weights),
            include_far=include_far,
        )

    def effective_weights(self) -> dict[str, float]:
        """Declared weights minus the components that cannot discriminate.

        A component whose score is the same for every posting adds no signal:
        with no target titles, no skill groups, or an empty sector vocabulary
        (the neutral multi-user template ships exactly that), keeping its share
        only dilutes the parts of the score that actually separate postings.
        Those shares are dropped and the rest renormalised back to 1.0, so the
        weights the UI shows match what the score really uses.
        """
        weights = self.weights.as_dict()
        if not (self.profile.titles_primary or self.profile.titles_secondary):
            weights["title"] = 0.0
        if not self.profile.skill_groups:
            weights["skills"] = 0.0
        if not (
            self.profile.sector_high
            or self.profile.sector_mid
            or self.profile.sector_low
        ):
            weights["sector"] = 0.0
        total = sum(weights.values())
        if total <= 0:
            return self.weights.as_dict()
        return {key: value / total for key, value in weights.items()}

    # ------------------------------------------------------------------
    def location_score(self, job: Job) -> tuple[float, str]:
        radius = max(1.0, self.profile.radius_km)
        if job.distance_km is None:
            # Unresolvable location: never a good sign for a radius search, but
            # keep a small nonzero value so it is still ranked when the caller
            # explicitly opts into far/unknown postings.
            return 0.2, "lokasi tidak dikenali dari teks lowongan"
        distance = float(job.distance_km)
        if distance <= 3.0:
            score = 1.0
        elif distance >= radius:
            # Beyond the radius: collapse quickly toward zero so a far posting
            # cannot outrank a nearby one just by matching the title well.
            score = max(0.0, 0.10 - (distance - radius) * 0.01)
        else:
            # Smooth falloff from 1.0 at 3 km to 0.20 at the radius edge.
            span = max(0.0, (distance - 3.0) / max(1.0, radius - 3.0))
            score = 1.0 - 0.80 * (span ** 1.2)
        if job.geo_confidence < 0.8:
            # City-level matches are weaker evidence than a district name.
            score *= 0.7
        detail = f"{job.area or job.location_raw or '?'} \u2248 {distance:.1f} km dari {self.profile.center_label}"
        if job.geo_confidence < 0.8:
            detail += " (perkiraan area, tidak spesifik)"
        return max(0.0, min(1.0, score)), detail

    # ------------------------------------------------------------------
    def title_score(self, job: Job) -> tuple[float, str]:
        title = normalize(job.title)
        if not title:
            return 0.0, ""
        best = 0.0
        best_target = ""
        for target in self.profile.titles_primary:
            score = _title_similarity(title, target)
            if score > best:
                best, best_target = score, target
        for target in self.profile.titles_secondary:
            score = _title_similarity(title, target) * 0.78
            if score > best:
                best, best_target = score, target

        reason = f"mirip dengan \u201c{best_target}\u201d" if best_target and best > 0.55 else ""

        for blocked in self.profile.titles_exclude:
            if normalize(blocked) and normalize(blocked) in title:
                best *= 0.35
                reason = f"judul mengandung \u201c{blocked}\u201d yang di luar target"
                break
        return max(0.0, min(1.0, best)), reason

    # ------------------------------------------------------------------
    def skill_score(self, job: Job) -> tuple[float, str]:
        if not self.profile.skill_groups:
            return 0.5, ""
        haystack = normalize(f"{job.title} {job.description} {job.employment_type}")
        if not haystack.strip():
            return 0.25, ""
        tokens = set(haystack.split())
        matched: list[str] = []
        earned = 0.0
        for group in self.profile.skill_groups:
            if any(term_hit(term, haystack, tokens) for term in group.terms):
                earned += group.weight
                matched.append(group.name)
        # ~38% of the total skill weight is enough to max out: requiring every
        # single tool would penalise good fits that phrase things differently.
        ceiling = sum(g.weight for g in self.profile.skill_groups) * 0.38
        score = min(1.0, earned / ceiling) if ceiling > 0 else 0.0
        top = ", ".join(matched[:6])
        reason = f"skill cocok: {top}" if matched else "tidak ada skill kunci terdeteksi di teks"
        return score, reason

    # ------------------------------------------------------------------
    def sector_score(self, job: Job) -> tuple[float, str]:
        haystack = normalize(f"{job.company} {job.title} {job.description}")
        if not haystack:
            return 0.4, ""
        tokens = set(haystack.split())
        for token in self.profile.sector_high:
            if term_hit(token, haystack, tokens):
                return 1.0, f"sektor sangat relevan (\u201c{token}\u201d)"
        for token in self.profile.sector_mid:
            if term_hit(token, haystack, tokens):
                return 0.72, f"sektor relevan (\u201c{token}\u201d)"
        for token in self.profile.sector_low:
            if term_hit(token, haystack, tokens):
                return 0.2, f"sektor kurang relevan (\u201c{token}\u201d)"
        return 0.45, ""

    # ------------------------------------------------------------------
    def seniority_score(self, job: Job) -> tuple[float, str]:
        title = normalize(job.title)
        tokens = set(title.split())
        score = 0.7  # unknown seniority gets a middling neutral value
        reason = ""
        # Rank words first (longest/most specific wins, so "general manager"
        # beats "manager"); a function-only word is read only when the title
        # names no rank at all ("Administrator").
        match = next(
            (
                (token, weight)
                for token, weight in _SENIORITY_BY_LENGTH
                if token not in _SENIORITY_FUNCTION_ONLY
                and _seniority_hit(token, title, tokens)
            ),
            None,
        ) or next(
            (
                (token, weight)
                for token, weight in _SENIORITY_BY_LENGTH
                if _seniority_hit(token, title, tokens)
            ),
            None,
        )
        if match is not None:
            token, weight = match
            score = weight
            if weight < 0.8:
                reason = f"level \u201c{token}\u201d di atas/bawah pengalaman {self.profile.years_experience:.0f} tahun"
            elif weight >= 0.95:
                reason = f"level \u201c{token}\u201d sesuai pengalaman"

        required = job.years_required
        if required is not None:
            have = self.profile.years_experience
            if required <= have + 0.5:
                fit = 1.0
            elif required <= have + 2:
                fit = 0.8
            elif required <= have + 4:
                fit = 0.5
            else:
                fit = 0.25
            score = (score + fit) / 2.0
            if required > have + 2:
                reason = f"butuh ~{required:.0f} th pengalaman, Anda {have:.0f} th"
        return max(0.0, min(1.0, score)), reason

    # ------------------------------------------------------------------
    def freshness_score(self, job: Job) -> tuple[float, str]:
        if job.posted_days is None:
            return 0.5, ""
        days = float(job.posted_days)
        for limit, value in self.profile.freshness_curve:
            if days <= limit:
                reason = ""
                if days <= 3:
                    reason = "posting baru"
                elif days > 45:
                    reason = f"posting lama ({days:.0f} hari)"
                return value, reason
        return 0.1, "posting lama"

    # ------------------------------------------------------------------
    def score(self, job: Job) -> Job:
        parts: dict[str, float] = {}
        reasons: list[str] = []
        content_reasons: list[str] = []

        title, why = self.title_score(job)
        parts["title"] = title
        if why:
            content_reasons.append(why)

        skills, why = self.skill_score(job)
        parts["skills"] = skills
        if why:
            content_reasons.append(why)

        sector, why = self.sector_score(job)
        parts["sector"] = sector
        if why:
            content_reasons.append(why)

        location, why = self.location_score(job)
        parts["location"] = location
        if why:
            reasons.append(why)

        seniority, why = self.seniority_score(job)
        parts["seniority"] = seniority
        if why:
            content_reasons.append(why)

        freshness, why = self.freshness_score(job)
        parts["freshness"] = freshness
        if why:
            content_reasons.append(why)

        weights = self.effective_weights()
        total = sum(parts[key] * weights.get(key, 0.0) for key in parts)
        job.score = round(total * 100.0, 2)
        job.breakdown = {k: round(v, 4) for k, v in parts.items()}
        job.reasons = content_reasons[:4] + reasons

        flags: list[str] = []
        if job.distance_km is None:
            flags.append("lokasi tidak dikenali")
        elif job.distance_km <= 5:
            flags.append("dekat")
        if job.geo_confidence and job.geo_confidence < 0.8:
            flags.append("lokasi kabur")
        if job.work_mode:
            flags.append(job.work_mode)
        if job.posted_days is not None and job.posted_days <= 3:
            flags.append("fresh")
        if job.years_required is not None and job.years_required > self.profile.years_experience + 2:
            flags.append("over-qualified")
        job.flags = flags
        return job

    def within_radius(self, job: Job) -> bool:
        if self.include_far:
            return True
        if job.distance_km is None:
            # An unresolved location cannot be confirmed to be inside the
            # radius, so it is treated as outside. Remote roles are exempt
            # because they are not tied to a place to begin with.
            return (job.work_mode or "").strip().lower() == "remote"
        return job.distance_km <= self.profile.radius_km


def term_hit(term: str, haystack: str, tokens: set[str]) -> bool:
    """Word-boundary-aware term match.

    Naive substring matching produces bad false positives on short keywords
    (``erp`` inside ``enterprise``, ``do`` inside ``document``), so single
    tokens are matched against the token set and phrases against a padded
    string.
    """
    normalized_term = normalize(term)
    if not normalized_term:
        return False
    if " " in normalized_term:
        return f" {normalized_term} " in f" {haystack} "
    return normalized_term in tokens


def _title_similarity(normalized_title: str, target: str) -> float:
    """Blend exact-token overlap with two fuzzy measures."""
    target_norm = normalize(target)
    if not target_norm:
        return 0.0
    if normalized_title == target_norm:
        return 1.0
    if target_norm in normalized_title:
        return 0.97
    token = token_set_ratio(normalized_title, target_norm) / 100.0
    partial = partial_ratio(normalized_title, target_norm) / 100.0
    return max(token, partial * 0.92)


__all__ = ["Ranker", "Weights", "term_hit"]
