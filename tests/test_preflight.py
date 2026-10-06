"""Tests for :mod:`jobradar.preflight`."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobradar.config import AppConfig, HttpConfig, Profile, SourceConfig
from jobradar.preflight import build_checklist


def make_profile() -> Profile:
    return Profile.from_dict(
        {
            "name": "Test Candidate",
            "headline": "Logistics staff",
            "years_experience": 4.0,
            "center": {"label": "Cawang", "lat": -6.243, "lon": 106.868, "radius_km": 12},
            "titles_primary": ["staff export import"],
            "keywords": ["export import"],
            "skill_groups": [{"name": "Dokumen", "weight": 3.0, "terms": ["pib"]}],
            "sector_high": ["freight forwarding"],
        }
    )


def make_config(tmp: str, *, sources: list[SourceConfig] | None = None) -> AppConfig:
    return AppConfig(
        profile=make_profile(),
        sources=sources if sources is not None else [SourceConfig(id="kalibrr", name="Kalibrr")],
        default_http=HttpConfig(),
        cache_path=str(Path(tmp) / "cache.sqlite3"),
        output_dir=str(Path(tmp) / "out"),
    )


def profile_dict() -> dict:
    return {
        "name": "Test Candidate",
        "headline": "Logistics staff",
        "years_experience": 4.0,
        "titles_primary": ["staff export import"],
        "titles_exclude": ["manager"],
        "keywords": ["export import"],
        "skill_groups": [{"name": "Dokumen", "weight": 3.0, "terms": ["pib"]}],
        "center": {"label": "Cawang", "lat": -6.243, "lon": 106.868, "radius_km": 12},
    }


class ChecklistTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _by_id(self, result: dict, check_id: str) -> dict:
        return next(c for c in result["checks"] if c["id"] == check_id)

    def test_healthy_config_passes(self):
        result = build_checklist(make_config(self._tmp.name), profile_dict=profile_dict())
        self.assertTrue(result["ok"])
        self.assertEqual(self._by_id(result, "profile")["status"], "ok")
        self.assertEqual(self._by_id(result, "location")["status"], "ok")
        self.assertEqual(self._by_id(result, "sources")["status"], "ok")
        self.assertEqual(self._by_id(result, "storage")["status"], "ok")

    def test_no_active_sources_fails(self):
        config = make_config(
            self._tmp.name,
            sources=[SourceConfig(id="off", name="Off", enabled=False)],
        )
        result = build_checklist(config, profile_dict=profile_dict())
        self.assertFalse(result["ok"])
        self.assertEqual(self._by_id(result, "sources")["status"], "fail")

    def test_incomplete_profile_fails(self):
        result = build_checklist(make_config(self._tmp.name), profile_dict={})
        self.assertFalse(result["ok"])
        self.assertEqual(self._by_id(result, "profile")["status"], "fail")

    def test_radius_without_areas_warns(self):
        config = make_config(self._tmp.name)
        config.profile.radius_km = 1.0
        config.profile.center_lat = 1.0
        config.profile.center_lon = 1.0
        result = build_checklist(config, profile_dict=profile_dict())
        self.assertEqual(self._by_id(result, "location")["status"], "warn")

    def test_live_probe_summarised(self):
        probes = [{"source": "kalibrr", "ok": True, "status": 200, "note": ""}]
        with mock.patch("jobradar.preflight._probe_sources", new=mock.AsyncMock(return_value=probes)):
            result = build_checklist(
                make_config(self._tmp.name), profile_dict=profile_dict(), live=True
            )
        self.assertEqual(self._by_id(result, "live")["status"], "ok")
        self.assertEqual(result["live"], probes)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
