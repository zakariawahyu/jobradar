"""Local web dashboard.

Uses only the standard library so it runs on any machine that can run the
crawler: ``http.server`` serves one static page and the JSON payload produced
by ``jobradar run``. Filtering and sorting happen in the browser.

The dashboard is *dynamic* when a user store is configured (the default for
``jobradar serve``): each visitor can register/login, upload a CV that becomes
their own ``profile.yaml``, tune the location and radius, walk a pre-flight
checklist, and only then start a crawl. Everything a user produces lives under
their own workspace directory (see :mod:`jobradar.users`), so two accounts never
see each other's jobs or HTTP cache.

With ``users_db=None`` the handler keeps the original single-user behaviour
(serve ``jobs.json``, else fall back to the SQLite history) so the module stays
usable and testable without accounts.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from jobradar.users import (
    DEFAULT_USER_DATA_DIR,
    DEFAULT_USERS_DB,
    SESSION_TTL_SECONDS,
    UserStore,
    Workspace,
)

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "jr_session"

# In-process crawl registry: one run at a time per user.
_RUNS: dict[str, dict[str, Any]] = {}
_RUN_LOCK = threading.Lock()


# --------------------------------------------------------------------------
# Helpers shared with the single-user mode
# --------------------------------------------------------------------------
def _payload_from_store(config_dir: str) -> dict[str, object] | None:
    """Rebuild the dashboard payload from the SQLite job history."""
    from jobradar.cli import _result_from_store

    try:
        result = _result_from_store(config_dir)
    except Exception:  # noqa: BLE001 - a missing config must not kill the server
        return None
    return result.to_dict() if result is not None else None


def _empty_payload(data_path: Path, *, wizard: bool = False) -> dict[str, object]:
    """State kosong untuk tab hasil.

    ``wizard=True`` dipakai alur multi-user: di sana "jalankan ``jobradar run``"
    menyesatkan, karena perintah itu menulis ke ``config/``, bukan ke workspace
    user (mis. setelah ganti profil, hasil lama memang dikosongkan).
    """
    if wizard:
        return {
            "meta": {"profile": "belum ada data", "total_jobs": 0},
            "sources": [],
            "jobs": [],
            "error": (
                "Belum ada hasil untuk profil ini. Buka langkah 5 di wizard lalu "
                "jalankan crawl (hasil lama dibuang saat profil atau lokasi berubah)."
            ),
        }
    return {
        "meta": {"profile": "belum ada data", "total_jobs": 0},
        "sources": [],
        "jobs": [],
        "error": (
            f"{data_path} belum ada dan riwayat SQLite kosong. "
            "Jalankan `python -m jobradar run` lebih dulu."
        ),
    }


class _Handler(BaseHTTPRequestHandler):
    data_path: Path = Path("data/out/jobs.json")
    config_dir: str = "config"
    users_db: str | None = None
    user_data_dir: str = DEFAULT_USER_DATA_DIR
    server_version = "JobRadar"

    # ------------------------------------------------------------------
    def log_message(self, fmt: str, *args: object) -> None:  # quieter console
        if self.path.startswith("/api"):
            return
        super().log_message(fmt, *args)

    # -- routing -------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        route = urlparse(self.path).path
        try:
            if route in ("/", "/index.html"):
                self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
                return
            if route == "/api/jobs":
                self._send_jobs()
                return
            if route == "/api/health":
                self._send_health()
                return
            if route == "/api/me":
                self._send_me()
                return
            if route == "/api/profile":
                self._get_profile()
                return
            if route == "/api/sources":
                self._send_sources()
                return
            if route == "/api/areas":
                self._send_areas()
                return
            if route == "/api/run":
                self._get_run()
                return
        except Exception as exc:  # noqa: BLE001 - never kill the server thread
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self.send_error(404, "not found")

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        route = urlparse(self.path).path
        try:
            if route == "/api/register":
                self._register()
                return
            if route == "/api/login":
                self._login()
                return
            if route == "/api/logout":
                self._logout()
                return
            if route == "/api/cv":
                self._upload_cv()
                return
            if route == "/api/profile":
                self._save_profile()
                return
            if route == "/api/location":
                self._save_location()
                return
            if route == "/api/preflight":
                self._preflight()
                return
            if route == "/api/run":
                self._start_run()
                return
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self.send_error(404, "not found")

    # -- request parsing -----------------------------------------------
    @property
    def _auth_enabled(self) -> bool:
        return bool(self.users_db)

    def _query(self) -> dict[str, str]:
        raw = parse_qs(urlparse(self.path).query)
        return {k: v[0] for k, v in raw.items() if v}

    def _cookie(self, name: str) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return None

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> dict[str, Any]:
        body = self._read_body()
        if not body:
            return {}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    # -- users / workspace ---------------------------------------------
    def _session_user(self) -> dict[str, Any] | None:
        if not self._auth_enabled:
            return None
        token = self._cookie(SESSION_COOKIE)
        if not token:
            return None
        with UserStore(self.users_db) as store:
            return store.session(token)

    def _require_user(self) -> dict[str, Any] | None:
        user = self._session_user()
        if user is None:
            self._send_json({"error": "perlu login"}, 401)
            return None
        return user

    def _workspace(self, user_id: str) -> Workspace:
        return Workspace(self.user_data_dir, user_id).ensure(self.config_dir)

    def _base_config_dir(self) -> Path:
        return Path(self.config_dir)

    def _cv_template(self) -> dict[str, object]:
        """Neutral vocabulary used to read a freshly uploaded CV.

        Prefers the generic ``profile.template.yaml`` (shared with the backend
        platform) so a new upload is matched against a neutral dictionary; older
        configs without it fall back to ``profile.yaml``. Either way the draft is
        built from the CV alone: ``_upload_cv`` parses with
        ``fallback_to_template=False`` so the previous profile's skill groups,
        titles, and keywords never leak into the next CV's draft.
        """
        from jobradar.config import load_yaml

        base = self._base_config_dir()
        for name in ("profile.template.yaml", "profile.yaml"):
            path = base / name
            if not path.exists():
                continue
            try:
                payload = load_yaml(path)
            except Exception:  # noqa: BLE001 - a bad template must not block uploads
                continue
            if isinstance(payload, dict):
                return payload
        return {}

    # -- GET endpoints -------------------------------------------------
    def _store_payload(self) -> dict[str, object] | None:
        return _payload_from_store(self.config_dir)

    def _send_jobs(self) -> None:
        if self._auth_enabled:
            user = self._require_user()
            if user is None:
                return
            ws = self._workspace(user["id"])
            if ws.jobs_json.exists():
                self._send_file(ws.jobs_json, "application/json; charset=utf-8")
                return
            payload = _payload_from_store(str(ws.config_dir))
            self._send_json(
                payload if payload is not None else _empty_payload(ws.jobs_json, wizard=True)
            )
            return
        if self.data_path.exists():
            self._send_file(self.data_path, "application/json; charset=utf-8")
            return
        payload = self._store_payload()
        self._send_json(payload if payload is not None else _empty_payload(self.data_path))

    def _send_health(self) -> None:
        payload: dict[str, Any] = {
            "ok": True,
            "auth": self._auth_enabled,
            "data": str(self.data_path),
            "exists": self.data_path.exists(),
            "history": self._store_payload() is not None,
            "serving": "json" if self.data_path.exists() else "sqlite",
        }
        if self._auth_enabled:
            try:
                with UserStore(self.users_db) as store:
                    payload["users"] = store.count()
            except Exception:  # noqa: BLE001
                payload["users"] = None
            user = self._session_user()
            payload["user"] = user["email"] if user else None
        self._send_json(payload)

    def _send_me(self) -> None:
        if not self._auth_enabled:
            self._send_json({"auth": False, "user": None})
            return
        user = self._require_user()
        if user is None:
            return
        from jobradar.cvparse import validate_profile

        ws = self._workspace(user["id"])
        profile = ws.profile_dict()
        self._send_json(
            {
                "auth": True,
                "user": user,
                "profile": profile,
                "warnings": validate_profile(profile) if profile is not None else [],
                "has_profile": profile is not None,
                "has_jobs": ws.jobs_json.exists(),
                "run": _RUNS.get(user["id"]),
            }
        )

    def _get_profile(self) -> None:
        user = self._require_user() if self._auth_enabled else None
        if self._auth_enabled and user is None:
            return
        from jobradar.cvparse import validate_profile

        if user is not None:
            profile = self._workspace(user["id"]).profile_dict()
        else:
            from jobradar.config import load_yaml

            try:
                profile = load_yaml(self._base_config_dir() / "profile.yaml")
            except FileNotFoundError:
                profile = None
        self._send_json(
            {
                "profile": profile,
                "warnings": validate_profile(profile) if profile is not None else [],
            }
        )

    def _send_sources(self) -> None:
        from jobradar.config import load_config

        config_dir = str(self._base_config_dir())
        try:
            config = load_config(config_dir)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": str(exc)}, 500)
            return
        self._send_json(
            {
                "sources": [
                    {"id": s.id, "name": s.name, "enabled": s.enabled, "risk": s.risk}
                    for s in config.sources
                ]
            }
        )

    def _send_areas(self) -> None:
        from jobradar.config import load_config
        from jobradar.geo import Gazetteer, nearby_areas

        query = self._query()
        label = (query.get("label") or "").strip()
        try:
            lat = float(query["lat"]) if query.get("lat") else None
            lon = float(query["lon"]) if query.get("lon") else None
        except ValueError:
            lat = lon = None
        resolved = ""
        if label and (lat is None or lon is None):
            match = Gazetteer().resolve(label)
            if match.matched and match.lat is not None and match.lon is not None:
                lat, lon = match.lat, match.lon
                resolved = match.area
        if lat is None or lon is None:
            # Fall back to the configured center so the step still previews.
            try:
                profile = load_config(str(self._base_config_dir())).profile
                lat, lon = profile.center_lat, profile.center_lon
                resolved = resolved or profile.center_label
            except Exception:  # noqa: BLE001
                lat, lon = -6.2430, 106.8680
        try:
            radius = float(query.get("radius") or 12.0)
        except ValueError:
            radius = 12.0
        areas = nearby_areas(lat, lon, radius)
        self._send_json(
            {
                "center": {"lat": lat, "lon": lon, "label": resolved},
                "radius_km": radius,
                "areas": [{"label": lbl, "distance_km": dist} for lbl, dist in areas],
            }
        )

    def _get_run(self) -> None:
        user = self._require_user() if self._auth_enabled else None
        if self._auth_enabled and user is None:
            return
        state = _RUNS.get(user["id"]) if user else None
        if state is None:
            self._send_json({"status": "idle"})
            return
        payload = dict(state)
        if state.get("status") == "running":
            payload["elapsed"] = round(time.time() - state.get("started", time.time()), 1)
        payload.pop("workspace", None)
        self._send_json(payload)

    # -- auth endpoints ------------------------------------------------
    def _register(self) -> None:
        if not self._auth_enabled:
            self._send_json({"error": "auth tidak aktif di server ini"}, 400)
            return
        data = self._read_json()
        try:
            with UserStore(self.users_db) as store:
                user = store.create_user(
                    str(data.get("email", "")),
                    str(data.get("password", "")),
                    str(data.get("name", "")),
                )
                token = store.create_session(user["id"])
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        self._send_json({"user": user}, headers={"Set-Cookie": self._cookie_header(token)})

    def _login(self) -> None:
        if not self._auth_enabled:
            self._send_json({"error": "auth tidak aktif di server ini"}, 400)
            return
        data = self._read_json()
        with UserStore(self.users_db) as store:
            user = store.verify(str(data.get("email", "")), str(data.get("password", "")))
            if user is None:
                self._send_json({"error": "email atau password salah"}, 401)
                return
            token = store.create_session(user["id"])
        self._send_json({"user": user}, headers={"Set-Cookie": self._cookie_header(token)})

    def _logout(self) -> None:
        token = self._cookie(SESSION_COOKIE)
        if self._auth_enabled and token:
            with UserStore(self.users_db) as store:
                store.destroy_session(token)
        self._send_json({"ok": True}, headers={"Set-Cookie": self._cookie_header("", 0)})

    def _cookie_header(self, token: str, max_age: int = SESSION_TTL_SECONDS) -> str:
        return (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        )

    # -- CV upload -----------------------------------------------------
    def _upload_cv(self) -> None:
        user = self._require_user()
        if user is None:
            return
        from jobradar.cvparse import CvParseError, draft_profile, extract_text

        data = self._read_body()
        if not data:
            self._send_json({"error": "tidak ada berkas yang diunggah"}, 400)
            return
        try:
            text = extract_text(data)
        except CvParseError as exc:
            self._send_json({"error": str(exc)}, 400)
            return
        # No fallback: uploading another CV must replace the headline, titles,
        # skill groups, and keywords with what *this* CV actually contains.
        profile = draft_profile(text, self._cv_template(), fallback_to_template=False)
        self._send_json(
            {
                "text": text[:6000],
                "chars": len(text),
                "profile": profile,
                "source": "pypdf" if _has_pypdf() else "stdlib",
            }
        )

    def _invalidate_results(self, ws) -> None:  # noqa: ANN001 - Workspace
        """Forget results that were scored against a profile that just changed.

        Both the per-user SQLite history and the last ``out/jobs.json`` describe
        the previous candidate, so keeping them would show one person's postings
        (and scores) next to another person's profile.
        """
        from jobradar.cache import Store

        try:
            store = Store(ws.cache_path)
            try:
                store.purge_jobs()
            finally:
                store.close()
        except Exception:  # noqa: BLE001 - a stale cache must never block a save
            pass
        if ws.jobs_json.exists():
            ws.jobs_json.unlink()

    def _save_profile(self) -> None:
        user = self._require_user()
        if user is None:
            return
        from jobradar.config import Profile
        from jobradar.cvparse import validate_profile

        data = self._read_json()
        profile = data.get("profile") if isinstance(data.get("profile"), dict) else data
        if not isinstance(profile, dict) or not profile:
            self._send_json({"error": "profil kosong"}, 400)
            return
        try:
            Profile.from_dict(profile)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": f"profil tidak valid: {exc}"}, 400)
            return
        ws = self._workspace(user["id"])
        previous = ws.profile_dict() or {}
        ws.save_profile(profile)
        if profile != previous:
            self._invalidate_results(ws)
        self._send_json(
            {"ok": True, "profile": profile, "warnings": validate_profile(profile)}
        )

    def _save_location(self) -> None:
        user = self._require_user()
        if user is None:
            return
        from jobradar.cvparse import validate_profile
        from jobradar.geo import Gazetteer

        ws = self._workspace(user["id"])
        profile = ws.profile_dict() or {}
        previous = dict(profile)
        data = self._read_json()
        center = dict(profile.get("center") or {})
        label = str(data.get("label") or center.get("label") or "").strip()
        lat = data.get("lat")
        lon = data.get("lon")
        if (lat is None or lon is None) and label:
            match = Gazetteer().resolve(label)
            if match.matched and match.lat is not None and match.lon is not None:
                lat, lon = match.lat, match.lon
                label = match.area
        if lat is not None:
            center["lat"] = float(lat)
        if lon is not None:
            center["lon"] = float(lon)
        if label:
            center["label"] = label
        if data.get("radius_km") is not None:
            center["radius_km"] = float(data["radius_km"])
        profile["center"] = center
        ws.save_profile(profile)
        # A moved centre changes every distance, so the old scores no longer hold.
        if profile != previous:
            self._invalidate_results(ws)
        self._send_json(
            {"ok": True, "center": center, "warnings": validate_profile(profile)}
        )

    # -- preflight & run -----------------------------------------------
    def _user_config(self, user_id: str):
        from jobradar.config import load_config

        ws = self._workspace(user_id)
        if not ws.profile_path.exists():
            raise FileNotFoundError("profil belum dibuat — selesaikan langkah unggah CV dulu")
        return load_config(str(ws.config_dir)), ws

    def _preflight(self) -> None:
        user = self._require_user()
        if user is None:
            return
        from jobradar.preflight import build_checklist

        data = self._read_json()
        try:
            config, ws = self._user_config(user["id"])
        except FileNotFoundError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        checklist = build_checklist(
            config, profile_dict=ws.profile_dict(), live=bool(data.get("live"))
        )
        self._send_json(checklist)

    def _start_run(self) -> None:
        user = self._require_user()
        if user is None:
            return
        data = self._read_json()
        try:
            config, ws = self._user_config(user["id"])
        except FileNotFoundError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        user_id = user["id"]
        with _RUN_LOCK:
            current = _RUNS.get(user_id)
            if current and current.get("status") == "running":
                self._send_json({"error": "crawl masih berjalan"}, 409)
                return
            _RUNS[user_id] = {
                "status": "running",
                "started": time.time(),
                "profile": config.profile.name,
                "phase": "menyiapkan",
            }
        default_keywords = len(config.profile.keywords) or 5
        options = {
            "sources": data.get("sources") or None,
            "radius_km": data.get("radius_km"),
            "max_keywords": int(data.get("max_keywords") or default_keywords),
            "max_pages": data.get("max_pages"),
            "min_score": float(data.get("min_score") or 0.0),
            "include_far": bool(data.get("include_far")),
            "allow_risky": bool(data.get("allow_risky")),
            "refresh": bool(data.get("refresh")),
            "enrich": data.get("enrich"),
        }
        thread = threading.Thread(
            target=_run_worker,
            args=(user_id, str(ws.config_dir), options),
            daemon=True,
        )
        thread.start()
        self._send_json({"started": True, "status": "running"})

    # -- low-level sending ---------------------------------------------
    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self.send_error(404, f"{path.name} tidak ditemukan")
            return
        payload = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(
        self,
        payload: object,
        status: int = 200,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


# --------------------------------------------------------------------------
# Background crawl
# --------------------------------------------------------------------------
def _run_worker(user_id: str, config_dir: str, options: dict[str, Any]) -> None:
    from jobradar.config import load_config
    from jobradar.pipeline import DEFAULT_ENRICH, run_pipeline, write_json
    from jobradar.report import write_csv, write_markdown, write_xlsx_report

    state = _RUNS.setdefault(user_id, {})
    try:
        state["phase"] = "mengambil lowongan"
        config = load_config(config_dir)
        result = asyncio.run(
            run_pipeline(
                config,
                only=options.get("sources"),
                radius_km=options.get("radius_km"),
                include_far=options.get("include_far", False),
                max_keywords=options.get("max_keywords") or 5,
                max_pages=options.get("max_pages"),
                allow_risky=options.get("allow_risky", False),
                refresh=options.get("refresh", False),
                min_score=options.get("min_score", 0.0),
                # Same contract as the platform API: unset means the default
                # detail pass, 0 means the user turned it off.
                enrich=(
                    DEFAULT_ENRICH
                    if options.get("enrich") is None
                    else int(options["enrich"])
                ),
            )
        )
        state["phase"] = "menulis laporan"
        out_dir = Path(config.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        write_csv(result, out_dir / "jobs.csv")
        write_xlsx_report(result, out_dir / "jobs.xlsx")
        write_markdown(result, out_dir / "laporan.md", top=30)
        write_json(result, out_dir / "jobs.json")
        state.update(
            {
                "status": "done",
                "phase": "selesai",
                "jobs": len(result.jobs),
                "seconds": result.seconds,
                "finished": time.time(),
                "notes": result.notes,
            }
        )
    except Exception as exc:  # noqa: BLE001 - report the failure to the UI
        state.update(
            {
                "status": "error",
                "phase": "gagal",
                "error": f"{type(exc).__name__}: {exc}",
                "finished": time.time(),
            }
        )


def _has_pypdf() -> bool:
    from jobradar.cvparse import HAS_PYPDF

    return HAS_PYPDF


# --------------------------------------------------------------------------
def serve(
    data_path: str | Path = "data/out/jobs.json",
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
    config_dir: str | Path = "config",
    users_db: str | Path | None = DEFAULT_USERS_DB,
    user_data_dir: str | Path = DEFAULT_USER_DATA_DIR,
) -> int:
    resolved = Path(data_path).resolve()
    _Handler.data_path = resolved
    _Handler.config_dir = str(config_dir)
    _Handler.users_db = str(users_db) if users_db else None
    _Handler.user_data_dir = str(user_data_dir)
    if users_db:
        Path(users_db).parent.mkdir(parents=True, exist_ok=True)
        Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    origin = (
        f"{resolved} (file)"
        if resolved.exists()
        else (
            f"riwayat SQLite di {config_dir}"
            if _payload_from_store(str(config_dir))
            else f"{resolved} BELUM ADA - jalankan `python -m jobradar run`"
        )
    )
    httpd = ThreadingHTTPServer((host, port), _Handler)
    url = f"http://{host}:{port}/"
    print()
    print("  JobRadar dashboard")
    print(f"    URL      : {url}")
    print(f"    data     : {origin}")
    print(f"    akun     : {users_db if users_db else 'nonaktif (mode single-user)'}")
    print(f"    workspace: {user_data_dir}/users/<id>/")
    print("    hentikan : Ctrl+C")
    print()
    if open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  dashboard dihentikan")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(serve())
