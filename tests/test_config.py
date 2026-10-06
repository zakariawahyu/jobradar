"""Tests for :mod:`jobradar.config`."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from jobradar.config import (
    HttpConfig,
    Profile,
    SourceConfig,
    _expand_env,
    load_config,
    parse_sources,
)
from jobradar.scoring import Weights

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"


class ExpandEnvTest(unittest.TestCase):
    def test_substitutes_from_environment(self):
        with mock.patch.dict(os.environ, {"JOBRADAR_TEST_KEY": "abc123"}):
            self.assertEqual(
                _expand_env({"key": "${JOBRADAR_TEST_KEY}"}), {"key": "abc123"}
            )

    def test_missing_variable_becomes_empty(self):
        os.environ.pop("JOBRADAR_DEFINITELY_MISSING", None)
        self.assertEqual(_expand_env("${JOBRADAR_DEFINITELY_MISSING}"), "")

    def test_walks_lists_and_keeps_other_types(self):
        with mock.patch.dict(os.environ, {"JOBRADAR_TEST_KEY": "x"}):
            payload = {"a": ["${JOBRADAR_TEST_KEY}", 5, None]}
            self.assertEqual(_expand_env(payload), {"a": ["x", 5, None]})


class ParseSourcesTest(unittest.TestCase):
    def test_empty_declaration_is_an_error(self):
        with self.assertRaises(ValueError):
            parse_sources({}, HttpConfig())

    def test_source_defaults_are_applied_and_http_overridden(self):
        payload = {
            "sources": [
                {"id": "a", "name": "A"},
                {"id": "b", "name": "B", "http": {"base_delay": 1.5}},
            ]
        }
        sources, pool = parse_sources(payload, HttpConfig(base_delay=9.0))
        self.assertEqual(pool, [])
        self.assertEqual(sources[0].http.base_delay, 9.0)
        self.assertEqual(sources[1].http.base_delay, 1.5)
        self.assertEqual(sources[0].id, "a")


class LoadConfigTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(CONFIG_DIR)

    def test_profile_is_read(self):
        profile = self.config.profile
        self.assertTrue(profile.name)
        self.assertAlmostEqual(profile.center_lat, -6.2430, places=4)
        self.assertAlmostEqual(profile.radius_km, 12.0, places=4)
        self.assertTrue(profile.titles_primary)
        self.assertTrue(profile.skill_groups)

    def test_freshness_curve_is_sorted(self):
        limits = [limit for limit, _ in self.config.profile.freshness_curve]
        self.assertEqual(limits, sorted(limits))

    def test_weights_are_normalised(self):
        weights = Weights.from_dict(self.config.profile.weights)
        self.assertAlmostEqual(sum(weights.as_dict().values()), 1.0, places=6)

    def test_high_risk_sources_stay_off(self):
        ids = {source.id for source in self.config.enabled_sources()}
        self.assertIn("kalibrr", ids)
        self.assertNotIn("linkedin", ids)
        self.assertNotIn("indeed", ids)
        self.assertNotIn("jsearch", ids)

    def test_risky_sources_are_opt_in(self):
        ids = {source.id for source in self.config.sources}
        self.assertIn("linkedin", ids)
        linkedin = next(s for s in self.config.sources if s.id == "linkedin")
        self.assertEqual(linkedin.risk, "high")
        self.assertFalse(linkedin.enabled)

    def test_env_gated_source_auto_enables(self):
        with mock.patch.dict(os.environ, {"JOBRADAR_RAPIDAPI_KEY": "secret"}):
            ids = {source.id for source in self.config.enabled_sources()}
        self.assertIn("jsearch", ids)

    def test_radius_override(self):
        config = load_config(CONFIG_DIR, radius_km=20)
        self.assertAlmostEqual(config.profile.radius_km, 20.0, places=4)

    def test_job_url_templates_build_real_links(self):
        """A source URL must not collapse to an empty path segment.

        Regression for Kalibrr (company page instead of a job), Glints (empty
        slug) and JobStreet (empty numeric id), all of which produced links
        that did not open the posting they named.
        """
        from jobradar.sources.generic import build_source

        by_id = {source.id: source for source in self.config.sources}
        cases = {
            "kalibrr": (
                {
                    "id": 269368,
                    "slug": "export-import-supervisor",
                    "company": {"code": "pt-evo-manufacturing-indonesia"},
                },
                "https://www.kalibrr.com/c/pt-evo-manufacturing-indonesia/jobs/269368/export-import-supervisor",
            ),
            "glints": (
                {"id": "b5564510", "title": "RELATIONSHIP OFFICER PROGRAM"},
                "https://glints.com/id/opportunities/jobs/relationship-officer-program/b5564510",
            ),
            "jobstreet": (
                {"id": 94946132},
                "https://id.jobstreet.com/id/job/94946132",
            ),
        }
        for source_id, (record, expected) in cases.items():
            adapter = build_source(
                by_id[source_id], session=None, profile=self.config.profile
            )
            raw = record.get("slug", "")
            self.assertEqual(adapter._url_from_record(record, raw), expected)

    def test_reactivated_portals_keep_their_working_endpoint(self):
        """Guard the three portals that needed a new data path to work again."""
        by_id = {source.id: source for source in self.config.sources}

        dealls = by_id["dealls"]
        self.assertEqual(dealls.engine, "nextdata")
        self.assertTrue(
            any("dehydratedState" in path for path in dealls.endpoints[0].item_paths)
        )

        techinasia = by_id["techinasia"]
        self.assertEqual(techinasia.engine, "json")
        self.assertEqual(techinasia.endpoints[0].method, "POST")
        self.assertEqual(techinasia.endpoints[0].item_paths, ["hits"])

        talentics = by_id["talentics"]
        self.assertEqual(talentics.engine, "json")
        self.assertTrue(talentics.warmup.get("url"))
        self.assertIn("organization.slug", talentics.url_template)


class ProfileDefaultsTest(unittest.TestCase):
    def test_minimal_profile_gets_safe_defaults(self):
        profile = Profile.from_dict({})
        self.assertEqual(profile.center_label, "Cawang, Jakarta Timur")
        self.assertAlmostEqual(profile.radius_km, 12.0, places=4)
        self.assertTrue(profile.freshness_curve)
        self.assertEqual(profile.all_titles, [])

    def test_weight_lookup_is_safe(self):
        profile = Profile.from_dict({"weights": {"title": 1.0}})
        self.assertEqual(profile.weight("title"), 1.0)
        self.assertEqual(profile.weight("does-not-exist"), 0.0)


class SourceConfigTest(unittest.TestCase):
    def test_unknown_keys_are_ignored(self):
        source = SourceConfig.from_dict(
            {"id": "a", "name": "A", "not_a_real_key": True}, HttpConfig()
        )
        self.assertEqual(source.id, "a")

    def test_warmup_block_is_parsed(self):
        source = SourceConfig.from_dict(
            {
                "id": "t",
                "name": "T",
                "warmup": {"url": "https://x.test/jobs", "csrf_meta": "csrf-token"},
            },
            HttpConfig(),
        )
        self.assertEqual(source.warmup["csrf_meta"], "csrf-token")

    def test_absent_warmup_block_is_empty(self):
        source = SourceConfig.from_dict({"id": "t", "name": "T"}, HttpConfig())
        self.assertEqual(source.warmup, {})

    def test_endpoints_are_parsed(self):
        source = SourceConfig.from_dict(
            {
                "id": "a",
                "name": "A",
                "endpoints": [{"url": "https://example.test/api", "item_paths": ["data"]}],
            },
            HttpConfig(),
        )
        self.assertEqual(len(source.endpoints), 1)
        self.assertEqual(source.endpoints[0].item_paths, ["data"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
