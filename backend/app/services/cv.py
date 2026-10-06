"""CV parsing wrapper around :mod:`jobradar.cvparse`."""

from __future__ import annotations

from typing import Any

from jobradar.cvparse import HAS_PYPDF, CvParseError, draft_profile, extract_text

__all__ = ["CvParseError", "parse_cv"]


def parse_cv(data: bytes, template: dict[str, Any]) -> dict[str, Any]:
    """Extract text from an uploaded CV and draft a structured profile.

    ``fallback_to_template=False``: a CV that matches nothing must not inherit
    the template's titles/skills/keywords, so each user's profile stays derived
    from their own CV rather than from whatever the template contains.
    """
    text = extract_text(data)
    return {
        "text": text,
        "chars": len(text),
        "profile": draft_profile(text, template, fallback_to_template=False),
        "source": "pypdf" if HAS_PYPDF else "stdlib",
    }
