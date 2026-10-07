"""Tests for the ranking engine in :mod:`jobradar.scoring`."""

from __future__ import annotations

import unittest

from jobradar.config import Profile
from jobradar.models import Job
from jobradar.scoring import Ranker, Weights, term_hit

# A tiny, deterministic profile: expectations below are arithmetic, not vibes.
PROFILE = Profile.from_dict(
    {
        "name": "Test Candidate",
        "years_experience": 4.2,
        "center": {"label": "Cawang", "lat": -6.2430, "lon": 106.8680, "radius_km": 12.0},
        "titles_primary": ["staff export import", "shipping officer"],
        "titles_secondary": ["freight forwarding staff"],
        "titles_exclude": ["manager", "intern", "software"],
        "skill_groups": [
            {"name": "Dokumen kepabeanan", "weight": 3.0, "terms": ["pib", "peb", "hs code"]},
            {"name": "Sistem enterprise", "weight": 1.0, "terms": ["erp", "sap", "do"]},
        ],
        "sector_high": ["freight forwarding", "logistik"],
        "sector_mid": ["import", "export"],
        "sector_low": ["banking"],
        "keywords": ["export import"],
        "languages": ["id"],
        "work_modes": ["onsite"],
        "weights": {
            "title": 1.0,
            "skills": 1.0,
            "sector": 1.0,
            "location": 1.0,
            "seniority": 1.0,
            "freshness": 1.0,
        },
        "freshness_curve": [[9999, 0.1], [30, 0.5], [7, 0.9], [3, 1.0]],
    }
)


def make_job(**overrides) -> Job:
    payload = {
        "source": "test",
        "source_id": "1",
        "title": "Staff Export Import",
        "company": "PT Freight Forwarding Nusantara",
        "location_raw": "Tebet, Jakarta Selatan",
        "description": "pib peb hs code",
        "distance_km": 2.0,
        "geo_confidence": 0.95,
        "years_required": 3.0,
        "posted_days": 1.0,
    }
    payload.update(overrides)
    return Job(**payload)


class TermHitTest(unittest.TestCase):
    """Short keywords must not match inside longer, unrelated words."""

    def test_word_boundary(self):
        haystack = "we run enterprise resource planning for our document flow"
        tokens = set(haystack.split())
        self.assertFalse(term_hit("erp", haystack, tokens))
        self.assertFalse(term_hit("do", haystack, tokens))
        self.assertTrue(term_hit("enterprise", haystack, tokens))

    def test_exact_token_matches(self):
        haystack = "mengurus do processing dan bill of lading"
        tokens = set(haystack.split())
        self.assertTrue(term_hit("do", haystack, tokens))
        self.assertTrue(term_hit("bill of lading", haystack, tokens))

    def test_phrase_needs_the_whole_phrase(self):
        haystack = "freight team forwarding desk"
        self.assertFalse(term_hit("freight forwarding", haystack, set(haystack.split())))

    def test_empty_term(self):
        self.assertFalse(term_hit("", "apa saja", {"apa"}))


class WeightsTest(unittest.TestCase):
    def test_defaults_sum_to_one(self):
        self.assertAlmostEqual(sum(Weights.from_dict(None).as_dict().values()), 1.0)

    def test_custom_weights_are_normalized(self):
        weights = Weights.from_dict(
            {"title": 2, "skills": 2, "sector": 2, "location": 2, "seniority": 1, "freshness": 1}
        )
        self.assertAlmostEqual(weights.title, 0.2)
        self.assertAlmostEqual(weights.freshness, 0.1)
        self.assertAlmostEqual(sum(weights.as_dict().values()), 1.0)

    def test_profile_keys_are_preserved(self):
        ranker = Ranker.from_profile(PROFILE)
        self.assertAlmostEqual(sum(ranker.weights.as_dict().values()), 1.0)


class EffectiveWeightsTest(unittest.TestCase):
    """Components that cannot vary must not keep diluting the score."""

    def _sparse(self, **overrides):
        payload = {
            "titles_primary": ["staff admin"],
            "skill_groups": [{"name": "Office", "weight": 1.0, "terms": ["excel"]}],
            "weights": {
                "title": 1,
                "skills": 1,
                "sector": 1,
                "location": 1,
                "seniority": 1,
                "freshness": 1,
            },
        }
        payload.update(overrides)
        return Profile.from_dict(payload)

    def test_full_profile_keeps_its_declared_weights(self):
        ranker = Ranker.from_profile(PROFILE)
        self.assertEqual(ranker.effective_weights(), ranker.weights.as_dict())

    def test_dead_sector_weight_is_redistributed(self):
        effective = Ranker.from_profile(self._sparse()).effective_weights()
        self.assertEqual(effective["sector"], 0.0)
        self.assertAlmostEqual(sum(effective.values()), 1.0)
        self.assertAlmostEqual(effective["title"], 0.2)

    def test_missing_titles_and_skills_are_dropped(self):
        profile = Profile.from_dict(
            {
                "sector_high": ["trading"],
                "weights": {
                    "title": 1,
                    "skills": 1,
                    "sector": 1,
                    "location": 1,
                    "seniority": 1,
                    "freshness": 1,
                },
            }
        )
        effective = Ranker.from_profile(profile).effective_weights()
        self.assertEqual(effective["title"], 0.0)
        self.assertEqual(effective["skills"], 0.0)
        self.assertAlmostEqual(sum(effective.values()), 1.0)

    def test_score_uses_the_effective_weights(self):
        job = Job(
            source="test",
            source_id="1",
            title="Staff Admin",
            description="excel",
            distance_km=2.0,
            geo_confidence=0.95,
            posted_days=1.0,
        )
        scored = Ranker.from_profile(self._sparse()).score(job)
        self.assertAlmostEqual(scored.score, 100.0, delta=0.01)


class ComponentTest(unittest.TestCase):
    def setUp(self):
        self.ranker = Ranker.from_profile(PROFILE)

    def test_title_exact_match_scores_one(self):
        score, reason = self.ranker.title_score(make_job())
        self.assertEqual(score, 1.0)
        self.assertIn("staff export import", reason)

    def test_excluded_title_is_penalised(self):
        score, reason = self.ranker.title_score(make_job(title="Manager Logistik"))
        self.assertLess(score, 0.5)
        self.assertIn("manager", reason.lower())

    def test_skill_group_detects_customs_documents(self):
        score, reason = self.ranker.skill_score(make_job())
        self.assertEqual(score, 1.0)
        self.assertIn("Dokumen kepabeanan", reason)

    def test_skill_empty_description_scores_zero(self):
        score, _ = self.ranker.skill_score(make_job(description=""))
        self.assertEqual(score, 0.0)

    def test_skill_does_not_match_erp_inside_enterprise(self):
        job = make_job(title="Analis Data", description="we use enterprise software")
        score, reason = self.ranker.skill_score(job)
        self.assertEqual(score, 0.0)
        self.assertIn("tidak ada", reason)

    def test_sector_high_beats_low(self):
        high, _ = self.ranker.sector_score(make_job())
        low, _ = self.ranker.sector_score(make_job(company="Banking Corp", title="Teller"))
        self.assertEqual(high, 1.0)
        self.assertLess(low, 0.3)

    def test_location_falloff_and_radius_floor(self):
        near, _ = self.ranker.location_score(make_job(distance_km=2.0))
        edge, _ = self.ranker.location_score(make_job(distance_km=12.0))
        far, _ = self.ranker.location_score(make_job(distance_km=30.0))
        self.assertEqual(near, 1.0)
        self.assertGreater(near, edge)
        self.assertGreater(edge, far)

    def test_vague_location_is_discounted(self):
        sharp, _ = self.ranker.location_score(make_job(geo_confidence=0.95))
        vague, _ = self.ranker.location_score(make_job(geo_confidence=0.55))
        self.assertAlmostEqual(vague, sharp * 0.7)

    def test_unknown_location_scores_low(self):
        unknown, _ = self.ranker.location_score(make_job(distance_km=None))
        near, _ = self.ranker.location_score(make_job(distance_km=2.0))
        self.assertLess(unknown, 0.3)
        self.assertLess(unknown, near)

    def test_seniority_matches_experience(self):
        staff, _ = self.ranker.seniority_score(make_job())
        intern, _ = self.ranker.seniority_score(
            make_job(title="Intern Marketing", years_required=None)
        )
        manager, _ = self.ranker.seniority_score(
            make_job(title="Manager Logistik", years_required=None)
        )
        self.assertEqual(staff, 1.0)
        self.assertLess(intern, 0.3)
        self.assertLess(manager, staff)

    def test_seniority_ignores_words_that_merely_contain_a_signal(self):
        """"Internal Audit" is not an internship, "Segment" is not a GM."""
        internal, _ = self.ranker.seniority_score(
            make_job(title="Internal Audit Staff", years_required=None)
        )
        staff, _ = self.ranker.seniority_score(
            make_job(title="Staff Administrasi", years_required=None)
        )
        self.assertEqual(internal, staff)
        segment, _ = self.ranker.seniority_score(
            make_job(title="Segment Manager", years_required=None)
        )
        manager, _ = self.ranker.seniority_score(
            make_job(title="Manager Logistik", years_required=None)
        )
        self.assertEqual(segment, manager)

    def test_function_words_do_not_outrank_the_level_word(self):
        """"Manager Administrasi" is a manager, not a staff clerk."""
        manager_admin, _ = self.ranker.seniority_score(
            make_job(title="Manager Administrasi", years_required=None)
        )
        manager, _ = self.ranker.seniority_score(
            make_job(title="Manager Logistik", years_required=None)
        )
        self.assertEqual(manager_admin, manager)
        supervisor, _ = self.ranker.seniority_score(
            make_job(title="Supervisor Administrasi", years_required=None)
        )
        self.assertAlmostEqual(supervisor, 0.70)
        # With no rank word at all the function still identifies a staff role.
        clerk, _ = self.ranker.seniority_score(
            make_job(title="Administrator", years_required=None)
        )
        self.assertAlmostEqual(clerk, 1.0)

    def test_internship_and_plurals_are_still_recognised(self):
        """Word boundaries must not lose the noun forms the vocabulary means."""
        internship, _ = self.ranker.seniority_score(
            make_job(title="Internship Program", years_required=None)
        )
        self.assertLess(internship, 0.3)
        analysts, _ = self.ranker.seniority_score(
            make_job(title="Data Analysts", years_required=None)
        )
        self.assertAlmostEqual(analysts, 0.85)
        supervisors, _ = self.ranker.seniority_score(
            make_job(title="Warehouse Supervisors", years_required=None)
        )
        self.assertAlmostEqual(supervisors, 0.70)
        assistants, _ = self.ranker.seniority_score(
            make_job(title="Assistant Managers", years_required=None)
        )
        self.assertAlmostEqual(assistants, 0.55)

    def test_more_specific_signal_beats_its_generic_part(self):
        """"General Manager" must use its own weight, not "Manager"'s.

        The vocabulary lists both; scanning it top-to-bottom made the generic
        "manager" entry win first, so the most senior title scored like a
        plain manager.
        """
        gm, _ = self.ranker.seniority_score(
            make_job(title="General Manager Operasional", years_required=None)
        )
        manager, _ = self.ranker.seniority_score(
            make_job(title="Manager Logistik", years_required=None)
        )
        director, _ = self.ranker.seniority_score(
            make_job(title="Director Operasional", years_required=None)
        )
        self.assertLess(gm, manager)
        self.assertAlmostEqual(gm, director, delta=0.1)

    def test_c_level_titles_are_not_plain_officers(self):
        """"Chief Operating Officer" must not ride on the word "officer"."""
        coo, _ = self.ranker.seniority_score(
            make_job(title="Chief Operating Officer", years_required=None)
        )
        officer, _ = self.ranker.seniority_score(
            make_job(title="Security Officer", years_required=None)
        )
        self.assertLess(coo, officer)

    def test_seniority_penalises_way_more_experience(self):
        close, _ = self.ranker.seniority_score(make_job(years_required=4.0))
        far, _ = self.ranker.seniority_score(make_job(years_required=10.0))
        self.assertGreater(close, far)

    def test_freshness_curve_is_order_independent(self):
        self.assertEqual(self.ranker.freshness_score(make_job(posted_days=1))[0], 1.0)
        self.assertEqual(self.ranker.freshness_score(make_job(posted_days=10))[0], 0.5)
        self.assertEqual(self.ranker.freshness_score(make_job(posted_days=400))[0], 0.1)
        # Unknown age is neutral, never zero.
        self.assertEqual(self.ranker.freshness_score(make_job(posted_days=None))[0], 0.5)


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.ranker = Ranker.from_profile(PROFILE)

    def test_strong_match_reaches_a_hundred(self):
        job = self.ranker.score(make_job())
        self.assertAlmostEqual(job.score, 100.0, delta=0.01)
        self.assertEqual(set(job.breakdown), {"title", "skills", "sector", "location", "seniority", "freshness"})
        self.assertIn("dekat", job.flags)
        self.assertIn("fresh", job.flags)
        self.assertTrue(job.reasons)

    def test_bad_match_scores_low(self):
        job = self.ranker.score(
            make_job(
                title="Manager Logistik",
                company="Banking Corp",
                description="",
                distance_km=30.0,
                years_required=12.0,
                posted_days=None,
            )
        )
        self.assertLess(job.score, 40.0)
        self.assertNotIn("dekat", job.flags)
        self.assertIn("over-qualified", job.flags)

    def test_flags_vague_location_and_work_mode(self):
        job = self.ranker.score(make_job(geo_confidence=0.5, work_mode="hybrid"))
        self.assertIn("lokasi kabur", job.flags)
        self.assertIn("hybrid", job.flags)

    def test_within_radius(self):
        self.assertTrue(self.ranker.within_radius(make_job(distance_km=5.0)))
        self.assertFalse(self.ranker.within_radius(make_job(distance_km=20.0)))
        # An unresolved location cannot be confirmed inside the radius, so it
        # is treated as outside — except for remote roles.
        self.assertFalse(self.ranker.within_radius(make_job(distance_km=None)))
        self.assertTrue(
            self.ranker.within_radius(make_job(distance_km=None, work_mode="remote"))
        )
        far_ranker = Ranker.from_profile(PROFILE, include_far=True)
        self.assertTrue(far_ranker.within_radius(make_job(distance_km=20.0)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
