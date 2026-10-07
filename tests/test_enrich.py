"""Tests for the description-enrichment pass.

Covers the three layers of :func:`jobradar.sources.detail.extract_description`,
:meth:`jobradar.sources.base.BaseSource.enrich`, and the two-pass scoring that
``run_pipeline(enrich=N)`` performs — all without touching the network.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jobradar.config import AppConfig, HttpConfig, Profile, SourceConfig
from jobradar.http.client import Response
from jobradar.models import Job
from jobradar.pipeline import run_pipeline
from jobradar.sources.base import BaseSource, FetchResult
from jobradar.sources.detail import extract_description

LONG_BODY = (
    "Bertanggung jawab mengurus dokumen kepabeanan PIB dan PEB, berkoordinasi "
    "dengan bea cukai, menyiapkan bill of lading dan delivery order, serta "
    "melakukan verifikasi invoice vendor dan rekonsiliasi statement of account. "
    "Kerja hybrid dengan jam kantor fleksibel di Jakarta Selatan."
)


def make_profile() -> Profile:
    return Profile.from_dict(
        {
            "name": "Test Candidate",
            "years_experience": 4.2,
            "center": {"label": "Cawang", "lat": -6.2430, "lon": 106.8680, "radius_km": 12.0},
            "titles_primary": ["staff export import"],
            "skill_groups": [
                {"name": "Dokumen kepabeanan", "weight": 3.0, "terms": ["pib", "peb"]},
                {"name": "Keuangan & billing", "weight": 2.0, "terms": ["invoice", "soa"]},
            ],
            "sector_high": ["freight forwarding"],
            "weights": {},
        }
    )


class ExtractDescriptionTest(unittest.TestCase):
    def test_prefers_matching_css_selector(self):
        html = (
            "<html><body>"
            "<div class='cookie-banner'>Kami memakai cookie.</div>"
            f"<div class='job-description'>{LONG_BODY}</div>"
            "</body></html>"
        )
        self.assertIn("kepabeanan", extract_description(html))

    def test_reads_embedded_json_record_by_id(self):
        payload = {
            "props": {
                "pageProps": {
                    "job": {
                        "id": "4242",
                        "title": "Staff Export Import",
                        "description": LONG_BODY,
                    }
                }
            }
        }
        html = (
            '<html><body><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(payload)
            + "</script></body></html>"
        )
        self.assertIn("bill of lading", extract_description(html, record_id="4242"))

    def test_configured_json_path_wins(self):
        payload = {"data": {"posting": {"body": LONG_BODY}}}
        html = '<script type="application/json">' + json.dumps(payload) + "</script>"
        found = extract_description(html, json_paths=["data.posting.body"])
        self.assertIn("rekonsiliasi", found)

    def test_falls_back_to_meta_description(self):
        html = (
            "<html><head>"
            f"<meta property='og:description' content='{LONG_BODY}'>"
            "</head><body><p>Hi</p></body></html>"
        )
        self.assertIn("kepabeanan", extract_description(html))

    def test_longest_layer_wins_over_a_short_teaser(self):
        # JobStreet ships a one-line teaser in a description-ish class while the
        # real body lives in a ``jobAdDetails`` block; the longer one must win.
        teaser = "Import staff untuk penempatan Jakarta."
        html = (
            "<html><body>"
            f"<div class='job-description-teaser'>{teaser}</div>"
            f"<div data-automation='jobAdDetails'>{LONG_BODY}</div>"
            "</body></html>"
        )
        found = extract_description(html)
        self.assertGreater(len(found), len(teaser))
        self.assertIn("kepabeanan", found)

    def test_configured_selector_beats_default(self):
        html = (
            "<html><body>"
            f"<div class='desc'>{LONG_BODY} plus detail tambahan</div>"
            "</body></html>"
        )
        found = extract_description(html, selectors=["div.desc"])
        self.assertIn("detail tambahan", found)

    def test_returns_empty_for_blank_input(self):
        self.assertEqual(extract_description(""), "")
        self.assertEqual(extract_description("   "), "")


class FakeSession:
    def __init__(self, response: Response) -> None:
        self._response = response
        self.stats = SimpleNamespace(requests=1, throttled=0, from_cache=0)

    async def get(self, url: str, **kwargs) -> Response:  # noqa: ARG002
        return self._response


class StubSource(BaseSource):
    async def fetch(self) -> FetchResult:  # pragma: no cover - never called here
        return FetchResult([])


def make_source(html: str, *, detail: dict | None = None) -> StubSource:
    cfg = SourceConfig(
        id="stub",
        name="Stub",
        engine="html",
        base_url="https://stub.test",
        detail=detail or {},
    )
    session = FakeSession(Response(url="https://stub.test/1", status=200, text=html))
    return StubSource(cfg, session, make_profile())


class BaseSourceEnrichTest(unittest.TestCase):
    def test_fills_description_and_refreshes_work_mode(self):
        html = f"<div class='job-description'>{LONG_BODY}</div>"
        source = make_source(html)
        job = Job(source="stub", source_id="1", title="Staff Export Import", url="https://stub.test/1")
        self.assertTrue(asyncio.run(source.enrich(job)))
        self.assertIn("kepabeanan", job.description)
        self.assertEqual(job.work_mode, "hybrid")

    def test_does_not_overwrite_a_longer_description(self):
        source = make_source("<div class='job-description'>pendek</div>")
        job = Job(
            source="stub",
            source_id="1",
            title="X",
            url="https://stub.test/1",
            description="A" * 200,
        )
        self.assertFalse(asyncio.run(source.enrich(job)))
        self.assertEqual(job.description, "A" * 200)

    def test_skips_jobs_without_a_url(self):
        source = make_source("<div class='job-description'>apa saja</div>")
        job = Job(source="stub", source_id="1", title="X")
        self.assertFalse(asyncio.run(source.enrich(job)))

    def test_http_error_is_swallowed(self):
        source = make_source("")
        source.session = FakeSession(Response(url="https://stub.test/1", status=404, text="nope"))
        job = Job(source="stub", source_id="1", title="X", url="https://stub.test/1")
        self.assertFalse(asyncio.run(source.enrich(job)))


class FakeEnrichAdapter:
    """A source whose detail page fills a description the list endpoint omitted."""

    def __init__(self, jobs: list[Job], html: str) -> None:
        self._jobs = jobs
        self._html = html
        self.session = mock.Mock(stats=mock.Mock(requests=0, throttled=0, from_cache=0))
        self.enriched = 0

    async def fetch(self) -> FetchResult:
        return FetchResult(list(self._jobs), endpoint_used="fake://endpoint", message="ok")

    async def enrich(self, job: Job) -> bool:
        description = extract_description(self._html)
        if len(description) <= len(job.description or ""):
            return False
        job.description = description
        self.enriched += 1
        return True


class PipelineEnrichTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store_path = Path(self._tmp.name) / "test.sqlite3"
        self.config = AppConfig(
            profile=make_profile(),
            sources=[SourceConfig(id="portal_a", name="Portal A", engine="json")],
            default_http=HttpConfig(),
            cache_path=str(self.store_path),
        )

    def _patch(self, adapter: FakeEnrichAdapter):
        patcher = mock.patch("jobradar.pipeline.build_source", return_value=adapter)
        self.addCleanup(patcher.stop)
        patcher.start()

    def _job(self) -> Job:
        return Job(
            source="portal_a",
            source_id="1",
            title="Staff Export Import",
            company="PT Forwarding Nusantara",
            location_raw="Tebet, Jakarta Selatan",
            url="https://portal-a.test/1",
            description="",  # empty: the detail page must supply the body
        )

    def test_enrichment_raises_the_skill_score(self):
        adapter = FakeEnrichAdapter([self._job()], f"<div class='job-description'>{LONG_BODY}</div>")
        self._patch(adapter)

        result = asyncio.run(run_pipeline(self.config, enrich=5))

        self.assertEqual(adapter.enriched, 1)
        self.assertEqual(len(result.jobs), 1)
        job = result.jobs[0]
        self.assertIn("kepabeanan", job.description)
        self.assertGreater(job.breakdown["skills"], 0.5)
        self.assertTrue(any("diperkaya" in note for note in result.notes))

    def test_no_enrich_means_no_detail_fetch(self):
        adapter = FakeEnrichAdapter([self._job()], f"<div class='job-description'>{LONG_BODY}</div>")
        self._patch(adapter)

        result = asyncio.run(run_pipeline(self.config))

        self.assertEqual(adapter.enriched, 0)
        self.assertEqual(result.jobs[0].description, "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
