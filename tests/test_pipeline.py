"""Tests for :mod:`jobradar.pipeline` (dedupe, selection, end-to-end run)."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobradar.cache import Store
from jobradar.cli import _result_from_dict, _result_from_store
from jobradar.config import AppConfig, HttpConfig, Profile, SourceConfig
from jobradar.models import Job, SourceReport
from jobradar.pipeline import (
    RunResult,
    _merge_duplicates,
    job_distance_known,
    run_pipeline,
    select_sources,
    write_json,
)
from jobradar.sources.base import FetchResult

def make_profile() -> Profile:
    """Fresh profile per test: ``run_pipeline`` mutates ``radius_km`` in place."""
    return Profile.from_dict(
        {
            "name": "Test Candidate",
            "years_experience": 4.2,
            "center": {
                "label": "Cawang",
                "lat": -6.2430,
                "lon": 106.8680,
                "radius_km": 12.0,
            },
            "titles_primary": ["staff export import"],
            "titles_secondary": ["admin gudang"],
            "skill_groups": [{"name": "Dokumen", "weight": 3.0, "terms": ["pib", "peb"]}],
            "sector_high": ["freight forwarding"],
            "weights": {},
        }
    )


def fixture_jobs() -> dict[str, list[Job]]:
    """Two portals advertising the same role, plus one role far outside radius."""
    return {
        "portal_a": [
            Job(
                source="portal_a",
                source_id="1",
                title="Staff Export Import",
                company="PT Forwarding Nusantara",
                location_raw="Tebet, Jakarta Selatan",
                description="pib peb",
                posted_raw="2 hari yang lalu",
            )
        ],
        "portal_b": [
            Job(
                source="portal_b",
                source_id="77",
                title="Staff Export Import",
                company="PT Forwarding Nusantara",
                location_raw="Tebet, Jakarta Selatan",
                description="pib peb hs code lengkap",
                url="https://example.test/77",
                salary_raw="Rp 7.000.000",
            ),
            Job(
                source="portal_b",
                source_id="88",
                title="Admin Gudang",
                company="PT Jauh Sejahtera",
                location_raw="Cikarang",
                description="warehouse",
            ),
        ],
    }


class FakeAdapter:
    def __init__(self, jobs: list[Job]) -> None:
        self._jobs = jobs
        # ``_run_one`` reads per-source request stats off the adapter's session.
        self.session = mock.Mock(stats=mock.Mock(requests=0, throttled=0, from_cache=0))

    async def fetch(self) -> FetchResult:
        return FetchResult(list(self._jobs), endpoint_used="fake://endpoint", message="ok")


def fake_build_source(cfg, session, profile, **kwargs):  # noqa: ARG001
    return FakeAdapter(fixture_jobs()[cfg.id])


class MergeDuplicatesTest(unittest.TestCase):
    def test_single_job_is_untouched(self):
        job = Job(source="a", source_id="1", title="X", company="Y")
        merged = _merge_duplicates([job])
        self.assertEqual(merged, [job])

    def test_richest_record_wins_and_missing_fields_are_filled(self):
        thin = Job(source="a", source_id="1", title="Staff Export Import", company="PT ABC", url="https://a.test/1")
        rich = Job(
            source="b",
            source_id="2",
            title="Staff Export Import",
            company="PT ABC",
            description="deskripsi lengkap",
            location_raw="Tebet",
        )
        merged = _merge_duplicates([thin, rich])
        self.assertEqual(len(merged), 1)
        keeper = merged[0]
        self.assertEqual(keeper.source, "b")
        self.assertEqual(keeper.also_on, ["a"])
        self.assertEqual(keeper.url, "https://a.test/1")  # filled from the sibling
        self.assertEqual(keeper.location_raw, "Tebet")

    def test_different_companies_do_not_collapse(self):
        merged = _merge_duplicates(
            [
                Job(source="a", source_id="1", title="Staff Export Import", company="PT ABC"),
                Job(source="a", source_id="2", title="Staff Export Import", company="PT XYZ"),
            ]
        )
        self.assertEqual(len(merged), 2)


class SelectSourcesTest(unittest.TestCase):
    def setUp(self):
        self.config = AppConfig(
            profile=make_profile(),
            sources=[
                SourceConfig(id="on", name="On"),
                SourceConfig(id="off", name="Off", enabled=False),
                SourceConfig(id="risky", name="Risky", enabled=False, risk="high"),
                SourceConfig(id="gated", name="Gated", enabled=False, requires_env="JOBRADAR_TEST_KEY"),
            ],
            default_http=HttpConfig(),
        )

    def test_only_enabled_by_default(self):
        ids = [s.id for s in select_sources(self.config, None, allow_risky=False)]
        self.assertEqual(ids, ["on"])

    def test_risky_opt_in(self):
        ids = [s.id for s in select_sources(self.config, None, allow_risky=True)]
        self.assertEqual(ids, ["on", "risky"])

    def test_env_gated_source(self):
        with mock.patch.dict(os.environ, {"JOBRADAR_TEST_KEY": "1"}):
            ids = [s.id for s in select_sources(self.config, None, allow_risky=False)]
        self.assertEqual(ids, ["on", "gated"])

    def test_only_filter(self):
        ids = [s.id for s in select_sources(self.config, ["off"], allow_risky=False)]
        self.assertEqual(ids, [])

    def test_job_distance_known(self):
        self.assertTrue(job_distance_known(Job(source="a", source_id="1", title="X", distance_km=1.0)))
        self.assertFalse(job_distance_known(Job(source="a", source_id="1", title="X")))


class PipelineRunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store_path = Path(self._tmp.name) / "test.sqlite3"
        self.config = AppConfig(
            profile=make_profile(),
            sources=[
                SourceConfig(id="portal_a", name="Portal A", engine="json"),
                SourceConfig(id="portal_b", name="Portal B", engine="json"),
            ],
            default_http=HttpConfig(),
            cache_path=str(self.store_path),
        )
        patcher = mock.patch("jobradar.pipeline.build_source", side_effect=fake_build_source)
        self.addCleanup(patcher.stop)
        patcher.start()

    def _run(self, **kwargs):
        store = Store(self.store_path)
        self.addCleanup(store.close)
        return asyncio.run(run_pipeline(self.config, store=store, **kwargs)), store

    def test_dedupes_across_portals_and_drops_far_roles(self):
        result, store = self._run()
        self.assertEqual(len(result.jobs), 1)
        keeper = result.jobs[0]
        self.assertEqual(keeper.source, "portal_b")
        self.assertEqual(keeper.also_on, ["portal_a"])
        self.assertTrue(keeper.area.startswith("Tebet"))
        self.assertAlmostEqual(keeper.distance_km, 2.2, delta=0.5)
        self.assertGreater(keeper.score, 50.0)
        self.assertEqual(len(result.reports), 2)
        self.assertTrue(all(report.ok for report in result.reports))
        self.assertEqual(store.job_count(), 1)
        self.assertTrue(any("lolos filter" in note for note in result.notes))

    def test_include_far_keeps_out_of_radius_roles(self):
        result, _ = self._run(include_far=True)
        self.assertEqual(len(result.jobs), 2)
        titles = {job.title for job in result.jobs}
        self.assertIn("Admin Gudang", titles)

    def test_min_score_filters_low_ranked(self):
        result, _ = self._run(min_score=40.0)
        self.assertTrue(all(job.score >= 40.0 for job in result.jobs))

    def test_no_active_sources_returns_empty_run(self):
        config = AppConfig(
            profile=make_profile(),
            sources=[],
            default_http=HttpConfig(),
            cache_path=str(Path(self._tmp.name) / "empty.sqlite3"),
        )
        result = asyncio.run(run_pipeline(config, only=["missing"]))
        self.assertEqual(result.jobs, [])
        self.assertIn("tidak ada sumber aktif", result.notes)

    def test_radius_override_is_applied(self):
        result, _ = self._run(radius_km=40.0)
        self.assertEqual(result.radius_km, 40.0)
        self.assertEqual(len(result.jobs), 2)


class StoreFallbackTest(unittest.TestCase):
    """``report`` must still work when ``jobs.json`` is gone."""

    def _config_dir(self, tmp: str, jobs: list[Job]) -> Path:
        config_dir = Path(tmp)
        (config_dir / "profile.yaml").write_text("name: Test Candidate\n", encoding="utf-8")
        cache = config_dir / "cache.sqlite3"
        (config_dir / "sources.yaml").write_text(
            f"app:\n  cache_path: {cache.as_posix()}\n"
            "sources:\n  - id: portal_a\n    name: Portal A\n",
            encoding="utf-8",
        )
        store = Store(cache)
        store.upsert_jobs(jobs)
        store.close()
        return config_dir

    def test_rebuilds_from_sqlite_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = self._config_dir(
                tmp,
                [Job(source="portal_a", source_id="1", title="Staff Export Import", score=80.0)],
            )
            result = _result_from_store(str(config_dir))
        self.assertIsNotNone(result)
        self.assertEqual(len(result.jobs), 1)
        self.assertEqual(result.jobs[0].title, "Staff Export Import")
        self.assertIn("SQLite", result.notes[0])

    def test_empty_history_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = self._config_dir(tmp, [])
            self.assertIsNone(_result_from_store(str(config_dir)))


class JsonRoundTripTest(unittest.TestCase):
    def test_write_json_then_rebuild_result(self):
        job = Job(source="portal_a", source_id="1", title="Staff Export Import", score=88.5)
        result = RunResult(
            jobs=[job],
            reports=[SourceReport(source="portal_a", name="Portal A", ok=True, jobs_found=1)],
            profile_name="Test Candidate",
            center="Cawang",
            radius_km=12.0,
            finished_at="2026-01-01T00:00:00+00:00",
            seconds=1.5,
            weights={"title": 0.3},
            notes=["note"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json(result, Path(tmp) / "jobs.json")
            payload = json.loads(path.read_text(encoding="utf-8"))
        rebuilt = _result_from_dict(payload)
        self.assertEqual(len(rebuilt.jobs), 1)
        self.assertEqual(rebuilt.jobs[0].title, "Staff Export Import")
        self.assertAlmostEqual(rebuilt.jobs[0].score, 88.5)
        self.assertEqual(rebuilt.profile_name, "Test Candidate")
        self.assertEqual(rebuilt.reports[0].name, "Portal A")
        self.assertEqual(rebuilt.notes, ["note"])
        self.assertAlmostEqual(rebuilt.radius_km, 12.0)
        self.assertEqual(rebuilt.weights, {"title": 0.3})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
