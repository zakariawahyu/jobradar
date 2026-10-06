"""Tests for :mod:`jobradar.sources.generic` parse/dedupe behaviour."""

from __future__ import annotations

import asyncio
import json
import unittest

from jobradar.cache import Store
from jobradar.config import EndpointCandidate, Profile, SourceConfig
from jobradar.http.client import Response
from jobradar.sources.generic import HtmlSource, JsonSource, NextDataSource


def make_profile() -> Profile:
    return Profile.from_dict(
        {"name": "Test", "center": {"label": "Cawang", "lat": -6.243, "lon": 106.868}}
    )


NEXT_HTML = """
<html><head></head><body>
<script id="__NEXT_DATA__" type="application/json">
{"props": {"pageProps": {"initialJobs": {"jobsInPage": [
  {"title": "Staff Export Import", "company": {"name": "PT ABC"}, "id": "1"},
  {"title": "Shipping Officer", "company": {"name": "PT XYZ"}, "id": "2"}
]}}}}
</script></body></html>
"""


class ParsePageDedupeTest(unittest.TestCase):
    """``parse_page`` must not consume the instance dedupe keys.

    ``fetch`` dedupes the accumulated pages itself; when ``parse_page`` also
    deduped, the second pass treated every key as already seen and returned an
    empty list, so every ``nextdata`` portal reported zero jobs.
    """

    def _source(self, cls):
        cfg = SourceConfig(id="p", name="P", engine="nextdata", base_url="https://example.test")
        return cls(cfg, session=None, profile=make_profile())

    def test_nextdata_parse_page_is_repeatable(self):
        src = self._source(NextDataSource)
        first, path = src.parse_page(NEXT_HTML)
        self.assertEqual(len(first), 2)
        self.assertIn("jobsInPage", path)
        second, _ = src.parse_page(NEXT_HTML)
        self.assertEqual(len(second), 2)  # would be 0 if ``_seen`` were poisoned

    def test_html_embedded_parse_page_is_repeatable(self):
        src = self._source(HtmlSource)
        first, _ = src.parse_page(NEXT_HTML)
        self.assertEqual(len(first), 2)
        second, _ = src.parse_page(NEXT_HTML)
        self.assertEqual(len(second), 2)


class _StubSession:
    """Session double that answers canned bodies per URL and records calls."""

    def __init__(self, routes: dict[str, str]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.store = Store(":memory:")

    async def get(
        self,
        url: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
        ttl: int | None = None,
        refresh: bool = False,
        accept: str = "text/html",
    ) -> Response:
        self.calls.append((url, dict(headers or {})))
        return Response(url=url, status=200, text=self.routes.get(url, ""))


class UrlTemplateTest(unittest.TestCase):
    """``url_template`` tokens resolve against the record, dotted paths included."""

    def _source(self, template: str) -> JsonSource:
        cfg = SourceConfig(
            id="p", name="P", engine="json",
            base_url="https://example.test", url_template=template,
        )
        return JsonSource(cfg, session=None, profile=make_profile())

    def test_single_field_token(self):
        src = self._source("https://example.test/jobs/{slug}")
        self.assertEqual(
            src._url_from_record({"slug": "staff-export"}, "staff-export"),
            "https://example.test/jobs/staff-export",
        )

    def test_dealls_two_field_token(self):
        src = self._source("https://dealls.com/loker/{slug}~{company.slug}")
        record = {"slug": "staff-export", "company": {"slug": "pt-abc"}}
        self.assertEqual(
            src._url_from_record(record, "staff-export"),
            "https://dealls.com/loker/staff-export~pt-abc",
        )

    def test_talentics_organization_slug_token(self):
        src = self._source("https://jobs.talentics.id/{organization.slug}/{slug}")
        record = {"slug": "inventory-analyst", "organization": {"slug": "bfi-finance"}}
        self.assertEqual(
            src._url_from_record(record, "inventory-analyst"),
            "https://jobs.talentics.id/bfi-finance/inventory-analyst",
        )

    def test_glints_title_slug_plus_id(self):
        src = self._source(
            "https://glints.com/id/opportunities/jobs/{title_slug}/{id}"
        )
        record = {"title": "RELATIONSHIP OFFICER PROGRAM", "id": "b5564510-bf8b"}
        self.assertEqual(
            src._url_from_record(record, ""),
            "https://glints.com/id/opportunities/jobs/relationship-officer-program/b5564510-bf8b",
        )

    def test_kalibrr_company_code_and_slug(self):
        src = self._source(
            "https://www.kalibrr.com/c/{company.code}/jobs/{id}/{slug}"
        )
        record = {
            "id": 269368,
            "slug": "export-import-supervisor",
            "company": {"code": "pt-evo-manufacturing-indonesia"},
        }
        self.assertEqual(
            src._url_from_record(record, "export-import-supervisor"),
            "https://www.kalibrr.com/c/pt-evo-manufacturing-indonesia/jobs/269368/export-import-supervisor",
        )

    def test_jobstreet_numeric_id(self):
        src = self._source("https://id.jobstreet.com/id/job/{id}")
        self.assertEqual(
            src._url_from_record({"id": 94965265}, ""),
            "https://id.jobstreet.com/id/job/94965265",
        )

    def test_techinasia_object_id_token(self):
        src = self._source("https://www.techinasia.com/jobs/{objectID}")
        record = {"objectID": "da299f97-b8f3-4f5d-806d-6e6b009bb1a2"}
        self.assertEqual(
            src._url_from_record(record, ""),
            "https://www.techinasia.com/jobs/da299f97-b8f3-4f5d-806d-6e6b009bb1a2",
        )

    def test_absolute_record_url_is_kept(self):
        src = self._source("https://example.test/jobs/{slug}")
        self.assertEqual(
            src._url_from_record({"slug": "x"}, "https://other.test/job/9"),
            "https://other.test/job/9",
        )

    def test_missing_token_renders_empty(self):
        src = self._source("https://www.techinasia.com/jobs/{objectID}")
        self.assertEqual(src._url_from_record({}, ""), "https://www.techinasia.com/jobs/")


class WarmupTest(unittest.TestCase):
    """Talentics-style warm-up: seed the jar, lift the CSRF token, replay it."""

    META = '<html><head><meta name="csrf-token" content="tok-123"></head></html>'

    def _source(self, warmup: dict) -> tuple[JsonSource, _StubSession]:
        cfg = SourceConfig(
            id="talentics", name="T", engine="json",
            base_url="https://jobs.example.test", warmup=warmup,
        )
        session = _StubSession({"https://jobs.example.test/jobs": self.META})
        return JsonSource(cfg, session=session, profile=make_profile()), session

    def test_csrf_meta_becomes_a_header(self):
        src, _ = self._source(
            {
                "url": "https://jobs.example.test/jobs",
                "csrf_meta": "csrf-token",
                "csrf_header": "X-CSRF-TOKEN",
                "extra_headers": {"Referer": "https://jobs.example.test/jobs"},
            }
        )
        asyncio.run(src.prepare())
        self.assertEqual(src.warmup_headers["X-CSRF-TOKEN"], "tok-123")
        self.assertEqual(src.warmup_headers["Referer"], "https://jobs.example.test/jobs")

    def test_content_before_name_attribute_order(self):
        src, _ = self._source(
            {"url": "https://jobs.example.test/jobs", "csrf_meta": "csrf-token"}
        )
        src.session.routes["https://jobs.example.test/jobs"] = (
            '<meta content="abc" name="csrf-token">'
        )
        asyncio.run(src.prepare())
        self.assertEqual(src.warmup_headers["X-CSRF-TOKEN"], "abc")

    def test_prepare_is_idempotent(self):
        src, session = self._source({"url": "https://jobs.example.test/jobs"})
        asyncio.run(src.prepare())
        asyncio.run(src.prepare())
        self.assertEqual(session.calls, [("https://jobs.example.test/jobs", {})])

    def test_without_warmup_the_session_is_untouched(self):
        src, session = self._source({})
        asyncio.run(src.prepare())
        self.assertEqual(session.calls, [])
        self.assertEqual(src.warmup_headers, {})

    def test_fetch_replays_the_token_on_the_api_call(self):
        jobs = json.dumps(
            {
                "data": [
                    {
                        "title": "Inventory Analyst",
                        "job_id": 1,
                        "slug": "inventory-analyst",
                        "organization": {"slug": "bfi-finance"},
                    }
                ]
            }
        )
        session = _StubSession(
            {
                "https://jobs.example.test/jobs": self.META,
                "https://jobs.example.test/ajaxs/jobs": jobs,
            }
        )
        cfg = SourceConfig(
            id="talentics", name="T", engine="json",
            base_url="https://jobs.example.test",
            url_template="https://jobs.example.test/{organization.slug}/{slug}",
            max_pages=1,
            pagination={"inject": False},
            keywords=["export import"],
            warmup={"url": "https://jobs.example.test/jobs", "csrf_meta": "csrf-token"},
            endpoints=[
                EndpointCandidate(
                    url="https://jobs.example.test/ajaxs/jobs",
                    params={"search": "{keyword}"},
                    item_paths=["data"],
                )
            ],
        )
        src = JsonSource(cfg, session=session, profile=make_profile())
        result = asyncio.run(src.fetch())

        self.assertEqual([job.title for job in result.jobs], ["Inventory Analyst"])
        self.assertEqual(
            result.jobs[0].url, "https://jobs.example.test/bfi-finance/inventory-analyst"
        )
        self.assertEqual(session.calls[0][0], "https://jobs.example.test/jobs")
        api_url, api_headers = session.calls[1]
        self.assertEqual(api_url, "https://jobs.example.test/ajaxs/jobs")
        self.assertEqual(api_headers["X-CSRF-TOKEN"], "tok-123")


if __name__ == "__main__":
    unittest.main()
