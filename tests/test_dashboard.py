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
from jobradar.pipeline import DEFAULT_ENRICH, RunResult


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

    def test_wizard_empty_payload_points_at_the_wizard(self):
        """Per-user results are produced by the wizard, not by the CLI."""
        payload = _empty_payload(Path("data/users/u1/out/jobs.json"), wizard=True)
        self.assertEqual(payload["jobs"], [])
        self.assertIn("wizard", payload["error"])
        self.assertNotIn("jobradar run", payload["error"])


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

        # The draft now comes from the CV alone (no fallback to the seed
        # profile), so the CV must state the target role itself.
        status, extracted = self._request(
            "/api/cv",
            data=b"Yunanda Lesta S.\nStaff Export Import\n6 years experience\nPIB PEB",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200)
        self.assertIn("profile", extracted)
        self.assertEqual(extracted["profile"]["titles_primary"], ["staff export import"])
        self.assertEqual(extracted["profile"]["keywords"], ["staff export import", "pib"])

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

    def test_cv_upload_replaces_previous_skill_groups(self):
        """A new CV must not inherit the saved profile's skill groups.

        Regression: uploading a second CV used to reuse ``profile.yaml`` as the
        parsing template *with* fallback enabled, so a CV matching nothing kept
        showing the old "Dokumen" group from the previously saved profile.
        """
        self._post_json(
            "/api/register", {"email": "swap@b.com", "password": "password1", "name": "Swap"}
        )
        # 1) First CV matches the seeded vocabulary ("pib").
        status, first = self._request(
            "/api/cv",
            data=b"Budi Santoso\nExport Import Staff\n6 tahun pengalaman\nPIB PEB",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200)
        first_groups = [g["name"] for g in first["profile"]["skill_groups"]]
        self.assertIn("Dokumen", first_groups)
        self._post_json("/api/profile", {"profile": first["profile"]})

        # 2) A completely different CV must produce its own (here: empty) groups.
        status, second = self._request(
            "/api/cv",
            data=b"Siti Aminah\nGuru Matematika\n8 tahun mengajar\nmengajar, kurikulum, penilaian siswa",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(second["profile"]["skill_groups"], [])
        self.assertNotIn("Dokumen", [g["name"] for g in second["profile"]["skill_groups"]])
        self.assertIn("Siti Aminah", second["profile"]["name"])

    def test_saving_another_profile_drops_the_old_results(self):
        """Scores belong to the profile that produced them.

        Regression: switching candidate in the wizard left the previous
        profile's postings in the per-user history and in ``out/jobs.json``, so
        the results tab mixed two people's jobs and scores.
        """
        from jobradar.cache import Store
        from jobradar.models import Job
        from jobradar.users import Workspace

        self._post_json(
            "/api/register", {"email": "mix@b.com", "password": "password1", "name": "Mix"}
        )
        status, first = self._request(
            "/api/cv",
            data=b"Budi Santoso\nStaff Export Import\n6 years experience\nPIB PEB",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200)
        self._post_json("/api/profile", {"profile": first["profile"]})

        _, me = self._request("/api/me")
        ws = Workspace(_Handler.user_data_dir, me["user"]["id"]).ensure(_Handler.config_dir)

        def _seed_results() -> None:
            store = Store(ws.cache_path)
            store.upsert_jobs([Job(source="kalibrr", source_id="1", title="X", score=8.0)])
            store.close()
            ws.jobs_json.write_text('{"meta": {}, "jobs": []}', encoding="utf-8")

        _seed_results()
        other = {
            "name": "Siti Aminah",
            "headline": "Guru Matematika",
            "titles_primary": ["guru matematika"],
            "keywords": ["mengajar"],
            "skill_groups": [],
            "center": {"label": "Bandung", "lat": -6.9175, "lon": 107.6191, "radius_km": 20},
        }
        status, saved = self._post_json("/api/profile", {"profile": other})
        self.assertEqual(status, 200)
        self.assertTrue(saved["ok"])

        store = Store(ws.cache_path)
        try:
            self.assertEqual(store.job_count(), 0)
        finally:
            store.close()
        self.assertFalse(ws.jobs_json.exists())

        # Re-saving the *same* profile is a no-op: the results must survive.
        _seed_results()
        self._post_json("/api/profile", {"profile": other})
        store = Store(ws.cache_path)
        try:
            self.assertEqual(store.job_count(), 1)
        finally:
            store.close()
        self.assertTrue(ws.jobs_json.exists())

    def test_saving_a_new_location_drops_the_old_results(self):
        """Distance drives the score, so a moved centre invalidates results."""
        from jobradar.cache import Store
        from jobradar.models import Job
        from jobradar.users import Workspace

        self._post_json(
            "/api/register", {"email": "loc@b.com", "password": "password1", "name": "Loc"}
        )
        _, me = self._request("/api/me")
        ws = Workspace(_Handler.user_data_dir, me["user"]["id"]).ensure(_Handler.config_dir)
        store = Store(ws.cache_path)
        store.upsert_jobs([Job(source="kalibrr", source_id="1", title="X", score=8.0)])
        store.close()

        self._post_json("/api/location", {"label": "Bandung", "radius_km": 20})
        store = Store(ws.cache_path)
        try:
            self.assertEqual(store.job_count(), 0)
        finally:
            store.close()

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

    def test_worker_enrichment_default_and_override(self):
        """The wizard may omit ``enrich``; then the platform default applies."""
        import time

        from jobradar import dashboard

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp)
            (config_dir / "profile.yaml").write_text("name: Test\n", encoding="utf-8")
            (config_dir / "sources.yaml").write_text(
                "sources:\n  - id: kalibrr\n    name: Kalibrr\n", encoding="utf-8"
            )
            cases = (
                ("enrich-omitted", {"max_keywords": 1}, DEFAULT_ENRICH),
                ("enrich-off", {"max_keywords": 1, "enrich": 0}, 0),
                ("enrich-custom", {"enrich": 3}, 3),
            )
            for user, options, expected in cases:
                dashboard._RUNS[user] = {"status": "running", "started": time.time()}
                self.addCleanup(dashboard._RUNS.pop, user, None)
                spy = mock.AsyncMock(return_value=RunResult())
                with mock.patch("jobradar.pipeline.run_pipeline", new=spy):
                    dashboard._run_worker(user, str(config_dir), options)
                self.assertEqual(spy.call_args.kwargs["enrich"], expected, user)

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
