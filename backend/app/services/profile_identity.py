"""Stable fingerprint of a candidate profile.

Scores are only meaningful relative to the profile that produced them, so every
stored posting (and every crawl) records a fingerprint of that profile. The
results endpoint then only returns rows matching the *current* profile, which
makes it structurally impossible for two candidates to appear in one list —
even for rows written before this rule existed, or by a crawl that was still
running when the profile changed.

The whole profile is hashed rather than only the scoring fields: any edit to a
saved profile should invalidate its results, which is the rule the product
already promises ("saving a new profile discards the old candidate's results").
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def profile_hash(profile: dict[str, Any] | None) -> str:
    """Return a short, stable hash of ``profile`` (empty profile -> ``""``)."""
    if not profile:
        return ""
    canonical = json.dumps(
        profile,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


__all__ = ["profile_hash"]
