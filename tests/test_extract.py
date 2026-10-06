"""Tests for :mod:`jobradar.sources.extract`."""

from __future__ import annotations

import json
import unittest

from jobradar.sources.extract import (
    css_all,
    css_first,
    dig,
    discover_item_path,
    extract_embedded_payloads,
    find_items,
    find_jobs_in_html,
    first_key,
    flatten_scalar,
    looks_like_job_list,
    maybe_json,
    node_attr,
    node_text,
    soup_of,
)

PAYLOAD = {
    "props": {
        "pageProps": {
            "data": {
                "jobs": [
                    {"title": "Staff Export Import", "company": {"name": "PT ABC"}},
                    {"title": "Shipping Officer", "company": {"name": "PT XYZ"}},
                ]
            }
        }
    }
}


class DigTest(unittest.TestCase):
    def test_nested_keys(self):
        self.assertEqual(dig(PAYLOAD, "props.pageProps.data"), PAYLOAD["props"]["pageProps"]["data"])

    def test_empty_path_returns_payload(self):
        self.assertIs(dig(PAYLOAD, ""), PAYLOAD)

    def test_list_index(self):
        self.assertEqual(dig(PAYLOAD, "props.pageProps.data.jobs.1.title"), "Shipping Officer")

    def test_list_wildcard_collects_values(self):
        self.assertEqual(
            dig(PAYLOAD, "props.pageProps.data.jobs.company.name"), ["PT ABC", "PT XYZ"]
        )

    def test_out_of_range_and_missing_keys(self):
        self.assertIsNone(dig(PAYLOAD, "props.pageProps.data.jobs.9.title"))
        self.assertIsNone(dig(PAYLOAD, "props.nope.deep"))
        self.assertIsNone(dig(None, "a.b"))

    def test_scalar_terminates(self):
        self.assertIsNone(dig({"a": 1}, "a.b"))


class FirstKeyTest(unittest.TestCase):
    def test_returns_first_non_empty_candidate(self):
        record = {"companyName": "PT Nusantara", "company": {"name": "Lain"}}
        self.assertEqual(first_key(record, ["company.name", "companyName"]), "Lain")
        self.assertEqual(first_key(record, ["companyMissing", "companyName"]), "PT Nusantara")

    def test_case_insensitive_fallback(self):
        self.assertEqual(first_key({"JobTitle": "Admin"}, ["jobTitle"]), "Admin")

    def test_no_match(self):
        self.assertIsNone(first_key({"a": 1}, ["b", "c"]))


class FlattenTest(unittest.TestCase):
    def test_dict_prefers_named_field(self):
        self.assertEqual(flatten_scalar({"name": "PT ABC", "id": 7}), "PT ABC")

    def test_scalars_and_lists(self):
        self.assertEqual(flatten_scalar(["A", "B"]), "A, B")
        self.assertEqual(flatten_scalar(None), "")
        self.assertEqual(flatten_scalar(42), "42")


class LooksLikeJobListTest(unittest.TestCase):
    def test_positive(self):
        self.assertTrue(looks_like_job_list([{"title": "X"}]))
        self.assertTrue(looks_like_job_list([{"position": "X"}]))

    def test_negative(self):
        self.assertFalse(looks_like_job_list([]))
        self.assertFalse(looks_like_job_list([{"foo": "bar"}]))
        self.assertFalse(looks_like_job_list({"title": "X"}))

    def test_feature_flags_are_not_jobs(self):
        flags = [{"__typename": "FeatureFlag", "name": "dstX", "variant": "on"}]
        self.assertFalse(looks_like_job_list(flags))


class ConfigPayloadGuardTest(unittest.TestCase):
    """Apollo caches ship feature flags right beside the real jobs (live Glints)."""

    def test_discovery_ignores_flag_branches(self):
        payload = {
            "props": {
                "apolloCache": {
                    "ROOT_QUERY": {
                        "getEnabledFeatureFlags(...)": [
                            {"__typename": "FeatureFlag", "name": "f1", "variant": "on"},
                            {"__typename": "FeatureFlag", "name": "f2", "variant": "off"},
                        ]
                    }
                },
                "pageProps": {
                    "initialJobs": {
                        "jobsInPage": [{"title": "Export Staff", "__typename": "Job"}]
                    }
                },
            }
        }
        items, path = discover_item_path(payload)
        self.assertEqual([item["title"] for item in items], ["Export Staff"])
        self.assertIn("jobsInPage", path)

    def test_configured_glints_path_wins(self):
        payload = {"props": {"pageProps": {"initialJobs": {"jobsInPage": [{"title": "A"}]}}}}
        items, path = find_items(payload, ["props.pageProps.initialJobs.jobsInPage"])
        self.assertEqual(path, "props.pageProps.initialJobs.jobsInPage")
        self.assertEqual(len(items), 1)


class DiscoveryTest(unittest.TestCase):
    def test_finds_deepest_job_array(self):
        items, path = discover_item_path(PAYLOAD)
        self.assertEqual(len(items), 2)
        self.assertEqual(path, "props.pageProps.data.jobs")

    def test_returns_empty_for_payload_without_jobs(self):
        items, path = discover_item_path({"a": {"b": [1, 2, 3]}})
        self.assertEqual(items, [])
        self.assertEqual(path, "")

    def test_find_items_uses_configured_path(self):
        items, path = find_items(PAYLOAD, ["props.pageProps.data.jobs"])
        self.assertEqual(len(items), 2)
        self.assertEqual(path, "props.pageProps.data.jobs")

    def test_find_items_falls_back_to_discovery(self):
        items, path = find_items(PAYLOAD, ["totally.wrong.path"])
        self.assertEqual(len(items), 2)
        self.assertEqual(path, "props.pageProps.data.jobs")


class MaybeJsonTest(unittest.TestCase):
    def test_parses_json(self):
        self.assertEqual(maybe_json('{"a": 1}'), {"a": 1})
        self.assertEqual(maybe_json("  [1, 2]  "), [1, 2])

    def test_rejects_html_challenge_page(self):
        self.assertIsNone(maybe_json("<!DOCTYPE html><html></html>"))
        self.assertIsNone(maybe_json(""))
        self.assertIsNone(maybe_json("{not json}"))


class EmbeddedPayloadTest(unittest.TestCase):
    def test_next_data_script_is_extracted(self):
        html = (
            '<html><body><script id="__NEXT_DATA__" type="application/json">'
            '{"props":{"jobs":[{"title":"X"}]}}'
            "</script></body></html>"
        )
        payloads = extract_embedded_payloads(html)
        self.assertEqual(len(payloads), 1)
        items, path = find_jobs_in_html(html)
        self.assertEqual(items[0]["title"], "X")
        self.assertTrue(path.startswith("embedded[0]"))

    def test_ld_json_script_is_extracted(self):
        html = '<script type="application/ld+json">{"@type": "JobPosting"}</script>'
        self.assertEqual(extract_embedded_payloads(html), [{"@type": "JobPosting"}])

    def test_html_without_payload(self):
        self.assertEqual(find_jobs_in_html("<html><body>kosong</body></html>"), ([], ""))
        self.assertEqual(extract_embedded_payloads("<html></html>"), [])


class ConfiguredItemPathTest(unittest.TestCase):
    """A configured path reaches arrays the structural search never sees.

    The live Dealls listing nests its job array under
    ``dehydratedState.queries[0].state.data.pages[0].docs`` — deeper than
    ``discover_item_path``'s depth budget — so without a configured path the
    portal reports zero jobs even though the data is right there in the page.
    """

    DOC_PATH = "props.pageProps.dehydratedState.queries.0.state.data.pages.0.docs"
    SHALLOW = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"jobs":[{"title":"X","id":"1"}]}}'
        "</script>"
    )
    JOB = {
        "role": "Staff Export Import",
        "slug": "staff-export-import",
        "id": "1",
        "company": {"name": "PT ABC", "slug": "pt-abc"},
    }

    def _html(self) -> str:
        payload = {
            "props": {
                "pageProps": {
                    "dehydratedState": {
                        "queries": [{"state": {"data": {"pages": [{"docs": [self.JOB]}]}}}]
                    }
                }
            }
        }
        return (
            '<script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(payload)
            + "</script>"
        )

    def test_discovery_alone_cannot_reach_the_payload(self):
        self.assertEqual(find_jobs_in_html(self._html()), ([], ""))

    def test_configured_path_wins(self):
        items, path = find_jobs_in_html(self._html(), [self.DOC_PATH])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["role"], "Staff Export Import")
        self.assertTrue(path.startswith("embedded[0]."))
        self.assertIn("docs", path)

    def test_unknown_configured_path_falls_back_to_discovery(self):
        items, _ = find_jobs_in_html(self.SHALLOW, ["props.pageProps.nope"])
        self.assertEqual([item["title"] for item in items], ["X"])


class HtmlSelectorTest(unittest.TestCase):
    HTML = """
    <div class="job-card">
      <h3 class="job-title">Staff Export Import</h3>
      <span class="company">PT Freight Forwarding</span>
      <a href="/jobs/123">Detail</a>
    </div>
    """

    def setUp(self):
        self.soup = soup_of(self.HTML)

    def test_css_first_returns_first_matching_selector(self):
        node = css_first(self.soup, [".job-title", "h3"])
        self.assertEqual(node.get_text(strip=True), "Staff Export Import")

    def test_css_all(self):
        self.assertEqual(len(css_all(self.soup, [".job-card"])), 1)
        self.assertEqual(css_all(self.soup, [".missing"]), [])

    def test_node_text_and_attr(self):
        self.assertEqual(node_text(self.soup, [".company"]), "PT Freight Forwarding")
        self.assertEqual(node_attr(self.soup, ["a"], "href"), "/jobs/123")
        self.assertEqual(node_text(self.soup, [".missing"]), "")
        self.assertEqual(node_attr(self.soup, [".missing"], "href"), "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
