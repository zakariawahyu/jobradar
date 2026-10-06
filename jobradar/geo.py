"""Distance + location resolution for job postings.

Turns a free-form location string such as ``"Tebet, Jakarta Selatan"`` into a
coordinate pair with a confidence score, then computes the great-circle
distance from a configured center point.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from jobradar.gazetteer import ALIASES, ALL_AREAS, NOISE_TOKENS
from jobradar.textutil import normalize

EARTH_RADIUS_KM = 6371.0088

# Higher = more trustworthy as a location signal.
_KIND_CONFIDENCE = {
    "kec": 0.95,
    "biz": 0.90,
    "landmark": 0.90,
    "industrial": 0.92,
    "city": 0.55,
}
_KIND_PRIORITY = {"kec": 4, "industrial": 4, "biz": 3, "landmark": 3, "city": 1}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


@dataclass(slots=True)
class LocationMatch:
    matched: bool
    area: str = ""
    lat: float | None = None
    lon: float | None = None
    confidence: float = 0.0
    key: str = ""
    kind: str = ""

    @property
    def is_vague(self) -> bool:
        return self.confidence < 0.8


class Gazetteer:
    """Normalized lookup over the bundled Jabodetabek coordinate table."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[float, float, str, str]] = {}
        for key, payload in ALL_AREAS.items():
            self._entries[normalize(key)] = payload
        for alias, target in ALIASES.items():
            payload = self._entries.get(normalize(target))
            if payload:
                self._entries[normalize(alias)] = payload
        # Longest keys first so specific beats generic during substring scans.
        self._keys_by_length = sorted(self._entries, key=len, reverse=True)

    # ------------------------------------------------------------------
    def _clean(self, raw: str) -> str:
        tokens = [t for t in normalize(raw).split() if t not in NOISE_TOKENS]
        return " ".join(tokens)

    def resolve(self, raw: str | None) -> LocationMatch:
        """Resolve a raw location string to coordinates."""
        cleaned = self._clean(raw or "")
        if not cleaned:
            return LocationMatch(matched=False, area=(raw or "").strip())

        exact = self._entries.get(cleaned)
        if exact:
            lat, lon, kind, label = exact
            return LocationMatch(
                True, label, lat, lon, _KIND_CONFIDENCE.get(kind, 0.5), cleaned, kind
            )

        # Substring scan: pick the most specific (= longest + highest priority) key.
        candidates: list[tuple[int, int, str, tuple[float, float, str, str]]] = []
        padded = f" {cleaned} "
        for key in self._keys_by_length:
            if len(key) < 3:
                continue
            if f" {key} " in padded or padded.startswith(f" {key} "):
                payload = self._entries[key]
                candidates.append(
                    (len(key), _KIND_PRIORITY.get(payload[2], 0), key, payload)
                )
        if candidates:
            candidates.sort(key=lambda item: (item[1], item[0]), reverse=True)
            _, priority, key, (lat, lon, kind, label) = candidates[0]
            confidence = _KIND_CONFIDENCE.get(kind, 0.5)
            # A single short hit inside a long string is weaker evidence.
            if len(key) <= 5 and len(cleaned.split()) > 3:
                confidence *= 0.85
            return LocationMatch(True, label, lat, lon, confidence, key, kind)

        return LocationMatch(matched=False, area=(raw or "").strip())


_DEFAULT_GAZETTEER: Gazetteer | None = None


def default_gazetteer() -> Gazetteer:
    """Process-wide singleton; the table is immutable so this is safe."""
    global _DEFAULT_GAZETTEER
    if _DEFAULT_GAZETTEER is None:
        _DEFAULT_GAZETTEER = Gazetteer()
    return _DEFAULT_GAZETTEER


def annotate_distance(job, center_lat: float, center_lon: float, gaz: Gazetteer | None = None):
    """Fill geo fields on a :class:`~jobradar.models.Job` in place."""
    gaz = gaz or default_gazetteer()
    match = gaz.resolve(job.location_raw)
    if not match.matched:
        job.geo_confidence = 0.0
        job.area = job.area or (job.location_raw or "").strip()
        job.distance_km = None
        return job
    job.area = match.area
    job.lat = match.lat
    job.lon = match.lon
    job.geo_confidence = match.confidence
    if match.lat is not None and match.lon is not None:
        job.distance_km = round(
            haversine_km(center_lat, center_lon, match.lat, match.lon), 2
        )
    return job


def nearby_areas(
    center_lat: float,
    center_lon: float,
    radius_km: float,
    gaz: Gazetteer | None = None,
) -> list[tuple[str, float]]:
    """Areas within ``radius_km`` of the center, nearest first (diagnostics)."""
    gaz = gaz or default_gazetteer()
    seen: set[str] = set()
    out: list[tuple[str, float]] = []
    for _, (lat, lon, _kind, label) in ALL_AREAS.items():
        if label in seen:
            continue
        seen.add(label)
        dist = haversine_km(center_lat, center_lon, lat, lon)
        if dist <= radius_km:
            out.append((label, round(dist, 2)))
    out.sort(key=lambda item: item[1])
    return out


__all__ = [
    "EARTH_RADIUS_KM",
    "Gazetteer",
    "LocationMatch",
    "annotate_distance",
    "default_gazetteer",
    "haversine_km",
    "nearby_areas",
]
