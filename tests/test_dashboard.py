"""Tests for :mod:`jobradar.dashboard`."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from jobradar.dashboard import _empty_payload, _Handler, _payload_from_store
from jobradar.pipeline import RunResult


class PayloadFromStoreTest(unittest.TestCase):
    def test_returns_none_without_history(self):
        with mock.patch("jobradar.cli._result_from_store", return_value=None):
            self.assertIsNone(_payload_from_store("config"))

    def test_serialises_the_rebuilt_result(self):
        result = RunResult(jobs=[], profile_name="Yunanda", notes=["dari sqlite"])
        with mock.patch("jobradar.cli._result_from_store", return_value=result):
            payload = _payload_from_store("config")
        self.assertEqual(payload["meta"]["profile"], "Yunanda")
        self.assertEqual(payload["jobs"], [])

    def test_broken_config_is_not_fatal(self):
        with mock.patch(
            "jobradar.cli._result_from_store", side_effect=FileNotFoundError("nope")
        ):
            self.assertIsNone(_payload_from_store("config"))

    def test_empty_payload_explains_what_to_run(self):
        payload = _empty_payload(Path("data/out/jobs.json"))
        self.assertEqual(payload["jobs"], [])
        self.assertIn("jobradar run", payload["error"])


class HttpRouteTest(unittest.TestCase):
    """Exercise the real handler over a loopback socket."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "jobs.json"
        _Handler.data_path = self.data
        _Handler.config_dir = self.tmp.name
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _get_json(self, path: str) -> tuple[int, dict]:
        with urllib.request.urlopen(self._url(path), timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_index_page_is_served(self):
        with urllib.request.urlopen(self._url("/"), timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertEqual(response.status, 200)
        self.assertIn("<html", body.lower())

    def test_jobs_endpoint_serves_the_json_file(self):
        self.data.write_text(
            json.dumps({"meta": {"total_jobs": 1}, "jobs": [{"title": "X"}]}),
            encoding="utf-8",
        )
        status, payload = self._get_json("/api/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(payload["jobs"][0]["title"], "X")

    def test_jobs_endpoint_falls_back_to_sqlite_history(self):
        result = RunResult(jobs=[], profile_name="Yunanda")
        with mock.patch("jobradar.cli._result_from_store", return_value=result):
            status, payload = self._get_json("/api/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(payload["meta"]["profile"], "Yunanda")

    def test_jobs_endpoint_reports_the_empty_state(self):
        with mock.patch("jobradar.cli._result_from_store", return_value=None):
            status, payload = self._get_json("/api/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(payload["jobs"], [])
        self.assertIn("error", payload)

    def test_health_endpoint_reports_the_source(self):
        with mock.patch("jobradar.cli._result_from_store", return_value=None):
            status, payload = self._get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["exists"])
        self.assertEqual(payload["serving"], "sqlite")


class AuthWizardRouteTest(unittest.TestCase):
    """End-to-end walk through register -> CV -> profile -> run over HTTP."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "config"
        self.config.mkdir()
        (self.config / "profile.yaml").write_text(
            "name: Seed User\nheadline: Logistics Staff\n"
            "titles_primary: [staff export import]\n"
            "keywords: [export import]\n"
            "skill_groups: [{name: Dokumen, weight: 3.0, terms: [pib]}]\n"
            "center: {label: Cawang, lat: -6.243, lon: 106.868, radius_km: 12}\n",
            encoding="utf-8",
        )
        (self.config / "sources.yaml").write_text(
            "app:\n  cache_path: data/shared.sqlite3\n  output_dir: data/out\n"
            "sources:\n  - id: kalibrr\n    name: Kalibrr\n    base_url: https://example.test\n",
            encoding="utf-8",
        )
        self.users_db = Path(self.tmp.name) / "users.db"
        _Handler.data_path = Path(self.tmp.name) / "jobs.json"
        _Handler.config_dir = str(self.config)
        _Handler.users_db = str(self.users_db)
        _Handler.user_data_dir = str(Path(self.tmp.name) / "data")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ""

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        _Handler.users_db = None
        self.tmp.cleanup()

    def _request(self, path: str, *, data: bytes | None = None, headers: dict | None = None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method="POST" if data is not None else "GET"
        )
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                set_cookie = response.headers.get("Set-Cookie")
                if set_cookie:
                    self.cookie = set_cookie.split(";", 1)[0]
                body = response.read().decode("utf-8")
                return response.status, json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8")
            finally:
                exc.close()
            return exc.code, json.loads(body) if body else {}

    def _post_json(self, path: str, payload: dict):
        return self._request(
            path, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}
        )

    def test_jobs_require_login_when_auth_is_on(self):
        status, payload = self._request("/api/jobs")
        self.assertEqual(status, 401)
        self.assertIn("perlu login", payload["error"])

    def test_register_login_and_profile_flow(self):
        status, payload = self._post_json(
            "/api/register", {"email": "a@b.com", "password": "password1", "name": "Ada"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(self.cookie.startswith("jr_session="))

        status, me = self._request("/api/me")
        self.assertEqual(status, 200)
        self.assertEqual(me["user"]["email"], "a@b.com")
        self.assertTrue(me["has_profile"])  # seeded from the base config

        status, extracted = self._request(
            "/api/cv",
            data=b"Yunanda Lesta S. | Shipping Officer\nShipping Officer with 6 years experience\nPIB PEB",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200)
        self.assertIn("profile", extracted)

        status, saved = self._post_json("/api/profile", {"profile": extracted["profile"]})
        self.assertEqual(status, 200)
        self.assertTrue(saved["ok"])

        status, loc = self._post_json("/api/location", {"label": "Tebet", "radius_km": 15})
        self.assertEqual(status, 200)
        self.assertEqual(loc["center"]["radius_km"], 15)

        status, areas = self._request("/api/areas?label=Cawang&radius=12")
        self.assertEqual(status, 200)
        self.assertTrue(areas["areas"])

        status, checklist = self._post_json("/api/preflight", {"live": False})
        self.assertEqual(status, 200)
        self.assertTrue(checklist["ok"])

    def test_run_endpoint_starts_and_reports_status(self):
        self._post_json(
            "/api/register", {"email": "r@b.com", "password": "password1", "name": "R"}
        )
        with mock.patch("jobradar.dashboard._run_worker", lambda *a, **k: None):
            status, payload = self._post_json("/api/run", {"sources": ["kalibrr"]})
        self.assertEqual(status, 200)
        self.assertTrue(payload["started"])
        status, run = self._request("/api/run")
        self.assertEqual(status, 200)
        self.assertIn(run["status"], ("running", "done"))

    def test_login_rejects_bad_password(self):
        self._post_json("/api/register", {"email": "z@b.com", "password": "password1"})
        self.cookie = ""
        status, payload = self._post_json("/api/login", {"email": "z@b.com", "password": "wrong"})
        self.assertEqual(status, 401)
        self.assertIn("salah", payload["error"])


class RunWorkerTest(unittest.TestCase):
    """The background worker must persist reports and expose a final state."""

    def test_worker_writes_outputs_and_marks_done(self):
        import time

        from jobradar import dashboard
        from jobradar.models import Job

        result = RunResult(
            jobs=[Job(source="kalibrr", source_id="1", title="Staff Export Import", score=80.0)],
            profile_name="Test",
            center="Cawang",
            radius_km=12.0,
            finished_at="2026-01-01T00:00:00+00:00",
            seconds=1.2,
            notes=["1 unik -> 1 lolos filter"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            (config_dir / "profile.yaml").write_text(
                "name: Test\ntitles_primary: [staff export import]\nkeywords: [export import]\n",
                encoding="utf-8",
            )
            (config_dir / "sources.yaml").write_text(
                f"app:\n  cache_path: {config_dir.as_posix()}/cache.sqlite3\n"
                f"  output_dir: {config_dir.as_posix()}/out\n"
                "sources:\n  - id: kalibrr\n    name: Kalibrr\n",
                encoding="utf-8",
            )
            dashboard._RUNS["worker-user"] = {"status": "running", "started": time.time()}
            self.addCleanup(dashboard._RUNS.pop, "worker-user", None)
            with mock.patch(
                "jobradar.pipeline.run_pipeline", new=mock.AsyncMock(return_value=result)
            ):
                dashboard._run_worker("worker-user", str(config_dir), {"max_keywords": 1})
            state = dashboard._RUNS["worker-user"]
            self.assertEqual(state["status"], "done")
            self.assertEqual(state["jobs"], 1)
            self.assertTrue((config_dir / "out" / "jobs.json").exists())
            self.assertTrue((config_dir / "out" / "jobs.csv").exists())

    def test_worker_reports_errors(self):
        import time

        from jobradar import dashboard

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            (config_dir / "profile.yaml").write_text("name: Test\n", encoding="utf-8")
            (config_dir / "sources.yaml").write_text(
                "sources:\n  - id: kalibrr\n    name: Kalibrr\n", encoding="utf-8"
            )
            dashboard._RUNS["boom-user"] = {"status": "running", "started": time.time()}
            self.addCleanup(dashboard._RUNS.pop, "boom-user", None)
            with mock.patch(
                "jobradar.pipeline.run_pipeline", new=mock.AsyncMock(side_effect=RuntimeError("nope"))
            ):
                dashboard._run_worker("boom-user", str(config_dir), {})
            self.assertEqual(dashboard._RUNS["boom-user"]["status"], "error")
            self.assertIn("nope", dashboard._RUNS["boom-user"]["error"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
