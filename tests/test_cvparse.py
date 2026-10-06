"""Tests for :mod:`jobradar.cvparse`."""

from __future__ import annotations

import unittest

from jobradar.cvparse import (
    CvParseError,
    _fix_font_offset,
    draft_profile,
    extract_text,
    validate_profile,
)

TEMPLATE = {
    "name": "Template Name",
    "headline": "Template headline",
    "years_experience": 1.0,
    "seniority": "junior",
    "titles_primary": ["staff export import", "shipping officer"],
    "titles_secondary": ["admin logistik"],
    "titles_exclude": ["manager"],
    "skill_groups": [
        {"name": "Dokumen", "weight": 3.0, "terms": ["pib", "peb", "hs code"]},
        {"name": "EMKL", "weight": 2.0, "terms": ["freight forwarding", "emkl"]},
    ],
    "sector_high": ["freight forwarding"],
    "sector_mid": ["trading"],
    "sector_low": ["banking"],
    "keywords": ["export import"],
    "languages": ["Bahasa Indonesia (native)"],
    "work_modes": ["onsite"],
    "center": {"label": "Cawang", "lat": -6.243, "lon": 106.868, "radius_km": 12},
    "weights": {"title": 0.3},
    "freshness_curve": [[3, 1.0], [9999, 0.2]],
    "score_floor": 0.0,
}

CV = """Yunanda Lesta S.
Shipping Officer | Export Import
Jakarta, Indonesia

PROFESSIONAL SUMMARY
Shipping officer with 6 years of experience in freight forwarding and EMKL.
Handles PIB, PEB, HS Code, and Bill of Lading documentation daily.

EXPERIENCE
Shipping Officer, PT Forwarding (2019-2025)
Admin Logistik, PT Gudang (2018-2019)

Skills: PIB, PEB, Customs Clearance, Microsoft Excel
Languages: Bahasa Indonesia, English
"""


class ExtractTextTest(unittest.TestCase):
    def test_plain_text_passes_through(self):
        self.assertIn("Hello", extract_text(b"Hello CV"))

    def test_empty_input_raises(self):
        with self.assertRaises(CvParseError):
            extract_text(b"")

    def test_unreadable_pdf_raises(self):
        with self.assertRaises(CvParseError):
            extract_text(b"%PDF-1.7\nnot really")

    def test_font_offset_is_recovered(self):
        # A subset-font stream shifts every character by +29 from ASCII.
        phrase = "Hello World Hello World Hello"
        encoded = "".join(chr(ord(c) - 29) if c not in "\n" else c for c in phrase)
        self.assertEqual(_fix_font_offset(encoded), phrase)

    def test_readable_text_is_left_alone(self):
        self.assertEqual(_fix_font_offset("Already readable"), "Already readable")


class DraftProfileTest(unittest.TestCase):
    def test_pulls_titles_skills_and_years(self):
        draft = draft_profile(CV, TEMPLATE)
        self.assertEqual(draft["name"], "Yunanda Lesta S.")
        self.assertGreaterEqual(draft["years_experience"], 6)
        self.assertIn("shipping officer", draft["titles_primary"])
        names = [g["name"] for g in draft["skill_groups"]]
        self.assertIn("Dokumen", names)
        self.assertIn("pib", draft["keywords"])
        self.assertIn("onsite", draft["work_modes"])

    def test_falls_back_to_template_when_text_is_sparse(self):
        draft = draft_profile("Just a name\n", TEMPLATE)
        self.assertEqual(draft["skill_groups"], TEMPLATE["skill_groups"])
        self.assertEqual(draft["titles_primary"], TEMPLATE["titles_primary"])
        self.assertEqual(draft["center"], TEMPLATE["center"])

    def test_no_fallback_when_disabled(self):
        # The multi-user platform disables fallback so an off-domain or sparse
        # CV never inherits the template's titles, skills, or keywords.
        draft = draft_profile("Just a name\n", TEMPLATE, fallback_to_template=False)
        self.assertEqual(draft["skill_groups"], [])
        self.assertEqual(draft["titles_primary"], [])
        self.assertEqual(draft["titles_secondary"], [])
        self.assertEqual(draft["keywords"], [])

    def test_draft_loads_as_a_profile(self):
        from jobradar.config import Profile

        draft = draft_profile(CV, TEMPLATE)
        profile = Profile.from_dict(draft)
        self.assertEqual(profile.name, "Yunanda Lesta S.")
        self.assertTrue(profile.titles_primary)


class ValidateProfileTest(unittest.TestCase):
    def test_clean_profile_has_no_errors(self):
        draft = draft_profile(CV, TEMPLATE)
        issues = validate_profile(draft)
        self.assertFalse([i for i in issues if i["level"] == "error"])

    def test_empty_profile_reports_errors(self):
        issues = validate_profile({})
        fields = {i["field"] for i in issues if i["level"] == "error"}
        self.assertIn("name", fields)
        self.assertIn("titles_primary", fields)
        self.assertIn("keywords", fields)

    def test_bad_radius_and_coordinates(self):
        issues = validate_profile(
            {
                "name": "X",
                "titles_primary": ["a"],
                "keywords": ["b"],
                "years_experience": 3,
                "center": {"lat": 999, "lon": 999, "radius_km": 0},
            }
        )
        fields = {i["field"] for i in issues}
        self.assertIn("center", fields)
        self.assertIn("center.radius_km", fields)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
