"""Tests for :mod:`jobradar.cvparse`."""

from __future__ import annotations

import unittest

from jobradar.cvparse import (
    CvParseError,
    _fix_font_offset,
    _guess_headline,
    _guess_name,
    _guess_years,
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


class HeuristicsTest(unittest.TestCase):
    """Field heuristics must not mistake boilerplate for candidate data."""

    def test_name_skips_cv_headers(self):
        text = "Curriculum Vitae\n\nProfessional Summary\nExperienced staff.\n"
        self.assertEqual(_guess_name(text), "")

    def test_name_prefers_the_real_name_line(self):
        text = "Curriculum Vitae\n\nYunanda Lesta S.\nShipping Officer\n"
        self.assertEqual(_guess_name(text), "Yunanda Lesta S.")

    def test_years_do_not_double_count_overlapping_ranges(self):
        # 2019-2025 and a concurrent 2020-2022 span six years, not eight.
        self.assertEqual(_guess_years("Work 2019-2025\nWork 2020-2022"), 6.0)

    def test_name_ignores_label_and_credentials(self):
        self.assertEqual(_guess_name("Nama: Budi Santoso\nJakarta\n"), "Budi Santoso")
        self.assertEqual(_guess_name("Ir. Budi Santoso, S.T.\n"), "Budi Santoso")
        self.assertEqual(
            _guess_name("Raden Mas Budi Santoso Putra\n"),
            "Raden Mas Budi Santoso Putra",
        )

    def test_headline_falls_back_to_a_role_line(self):
        text = "Budi Santoso\nLogistics Officer\nJakarta, Indonesia\n"
        self.assertEqual(_guess_headline(text), "Logistics Officer")

    def test_titles_match_regardless_of_word_order(self):
        # "Export Import Staff" still names the target "staff export import".
        draft = draft_profile("Budi Santoso\nExport Import Staff\n", TEMPLATE)
        self.assertIn("staff export import", draft["titles_primary"])

    def test_headline_ignores_the_contact_strip(self):
        text = (
            "Yunanda Lesta S.\n"
            "Jakarta | a@b.com | 0812-3456-7890\n"
            "Shipping Officer | Export Import\n"
        )
        self.assertEqual(_guess_headline(text), "Shipping Officer | Export Import")

    def test_keywords_lead_with_titles_not_generic_tokens(self):
        draft = draft_profile(CV, TEMPLATE)
        self.assertEqual(draft["keywords"][0], "shipping officer")

    def test_ambiguous_place_name_does_not_invent_a_skill_group(self):
        """"Central Java" is an island, not the Java programming language.

        Regression: a lone ambiguous token used to create a whole competency —
        this CV got a "Rekayasa perangkat lunak" group with no such skill.
        """
        template = {
            "skill_groups": [
                {
                    "name": "Rekayasa perangkat lunak",
                    "weight": 1.5,
                    "terms": ["java", "python", "git", "api"],
                },
                {"name": "Logistik", "weight": 1.5, "terms": ["gudang", "shipping"]},
            ]
        }
        cv = "Budi Santoso\nStaff Gudang\nBekasi, Central Java\nShipping and gudang operations"
        names = [
            g["name"]
            for g in draft_profile(cv, template, fallback_to_template=False)["skill_groups"]
        ]
        self.assertNotIn("Rekayasa perangkat lunak", names)
        self.assertIn("Logistik", names)

    def test_indonesian_fire_word_is_not_a_software_skill(self):
        template = {
            "skill_groups": [
                {"name": "Rekayasa perangkat lunak", "weight": 1.5, "terms": ["api"]}
            ]
        }
        cv = "Budi\nPetugas Pemadam Kebakaran\nMenangani api dan banjir"
        draft = draft_profile(cv, template, fallback_to_template=False)
        self.assertEqual(draft["skill_groups"], [])

    def test_ambiguous_term_with_a_real_companion_keeps_the_group(self):
        template = {
            "skill_groups": [
                {
                    "name": "Rekayasa perangkat lunak",
                    "weight": 1.5,
                    "terms": ["java", "git", "api"],
                }
            ]
        }
        strong = draft_profile(
            "Dewi\nBackend Developer\nJava, Git", template, fallback_to_template=False
        )
        self.assertEqual([g["name"] for g in strong["skill_groups"]], ["Rekayasa perangkat lunak"])
        # Two ambiguous terms also corroborate each other.
        ambiguous_only = {
            "skill_groups": [
                {"name": "Rekayasa perangkat lunak", "weight": 1.5, "terms": ["java", "spring"]}
            ]
        }
        pair = draft_profile(
            "Dewi\nJava dan Spring framework", ambiguous_only, fallback_to_template=False
        )
        self.assertEqual([g["name"] for g in pair["skill_groups"]], ["Rekayasa perangkat lunak"])

    def test_no_fallback_leaves_languages_and_work_modes_empty(self):
        draft = draft_profile("Just a name\n", TEMPLATE, fallback_to_template=False)
        self.assertEqual(draft["languages"], [])
        self.assertEqual(draft["work_modes"], [])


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
