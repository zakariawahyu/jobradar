"""Per-step pre-flight checks shown before a crawl is allowed to run.

The dashboard runs the wizard step by step; this module turns the resulting
:class:`~jobradar.config.AppConfig` into a checklist the user can read. Local
checks are cheap and always run. The optional ``live`` probe sends a single
light request per enabled portal (its base URL) so a dead portal is obvious
before a real crawl spends the rate-limit budget.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from jobradar.config import AppConfig
from jobradar.cvparse import validate_profile
from jobradar.geo import nearby_areas


def _check(check_id: str, label: str, status: str, detail: str = "") -> dict[str, str]:
    return {"id": check_id, "label": label, "status": status, "detail": detail}


def build_checklist(
    config: AppConfig,
    *,
    profile_dict: dict[str, Any] | None = None,
    live: bool = False,
) -> dict[str, Any]:
    """Return ``{ok, checks, sources, live}`` for the current configuration.

    ``status`` is one of ``ok`` (good), ``warn`` (works but worth a look) or
    ``fail`` (blocks the crawl). ``ok`` on the envelope is False only when a
    ``fail`` is present.
    """
    checks: list[dict[str, str]] = []
    profile = config.profile

    # 1. Profile completeness -----------------------------------------
    issues = validate_profile(profile_dict) if profile_dict is not None else []
    errors = [i for i in issues if i["level"] == "error"]
    warnings = [i for i in issues if i["level"] == "warn"]
    if errors:
        checks.append(
            _check(
                "profile",
                "Profil kandidat",
                "fail",
                "; ".join(i["message"] for i in errors),
            )
        )
    else:
        detail = (
            f"{profile.name}: {len(profile.titles_primary)} judul utama, "
            f"{len(profile.skill_groups)} kelompok skill, {len(profile.keywords)} keyword"
        )
        checks.append(
            _check("profile", "Profil kandidat", "warn" if warnings else "ok", detail)
        )

    # 2. Location & radius --------------------------------------------
    try:
        areas = nearby_areas(profile.center_lat, profile.center_lon, profile.radius_km)
    except Exception:  # noqa: BLE001 - a bad coordinate must not crash the check
        areas = []
    if not areas:
        checks.append(
            _check(
                "location",
                "Lokasi & radius",
                "warn",
                f"Tidak ada area gazetteer dalam {profile.radius_km:.0f} km dari "
                f"{profile.center_label}. Perbesar radius atau pindahkan titik pusat.",
            )
        )
    else:
        checks.append(
            _check(
                "location",
                "Lokasi & radius",
                "ok",
                f"{profile.center_label}, radius {profile.radius_km:.0f} km "
                f"mencakup {len(areas)} area terdeteksi.",
            )
        )

    # 3. Portals ------------------------------------------------------
    from jobradar.pipeline import select_sources

    active = select_sources(config, None, allow_risky=False)
    if not active:
        checks.append(
            _check("sources", "Portal aktif", "fail", "Tidak ada portal aktif yang dikonfigurasi.")
        )
    else:
        checks.append(
            _check(
                "sources",
                "Portal aktif",
                "ok",
                f"{len(active)} portal: {', '.join(s.id for s in active)}",
            )
        )

    # 4. Output & cache paths -----------------------------------------
    try:
        Path(config.output_dir).mkdir(parents=True, exist_ok=True)
        Path(config.cache_path).parent.mkdir(parents=True, exist_ok=True)
        checks.append(
            _check(
                "storage",
                "Penyimpanan hasil",
                "ok",
                f"cache: {config.cache_path} · output: {config.output_dir}",
            )
        )
    except OSError as exc:
        checks.append(_check("storage", "Penyimpanan hasil", "fail", str(exc)))

    # 5. Optional live probe ------------------------------------------
    live_results: list[dict[str, Any]] = []
    if live and active:
        try:
            live_results = asyncio.run(_probe_sources(config, active))
        except Exception as exc:  # noqa: BLE001 - a probe failure is not fatal
            checks.append(_check("live", "Probe portal", "warn", f"probe gagal: {exc}"))
        else:
            down = [r["source"] for r in live_results if not r["ok"]]
            checks.append(
                _check(
                    "live",
                    "Probe portal",
                    "warn" if down else "ok",
                    (
                        f"{len(active) - len(down)}/{len(active)} portal merespons; "
                        f"bermasalah: {', '.join(down)}"
                        if down
                        else f"Semua {len(active)} portal merespons."
                    ),
                )
            )

    ok = all(c["status"] != "fail" for c in checks)
    return {
        "ok": ok,
        "checks": checks,
        "sources": [s.id for s in active],
        "live": live_results,
    }


async def _probe_sources(config: AppConfig, sources: list) -> list[dict[str, Any]]:
    """One light request per portal, to the configured base URL."""
    from jobradar.cache import Store
    from jobradar.http.client import BlockedError, FetchError, PoliteClient

    store = Store(config.cache_path)
    client = PoliteClient(store, ua_pool=config.user_agent_pool)
    results: list[dict[str, Any]] = []
    try:
        for cfg in sources:
            url = cfg.base_url or (cfg.endpoints[0].url if cfg.endpoints else "")
            if not url:
                results.append({"source": cfg.id, "ok": False, "status": 0, "note": "tanpa base_url"})
                continue
            session = client.session_for(cfg)
            try:
                resp = await session.get(url)
                results.append(
                    {
                        "source": cfg.id,
                        "ok": bool(resp.ok),
                        "status": int(resp.status),
                        "note": "" if resp.ok else f"HTTP {resp.status}",
                    }
                )
            except BlockedError as exc:
                results.append({"source": cfg.id, "ok": False, "status": 0, "note": f"diblokir: {exc}"})
            except FetchError as exc:
                results.append({"source": cfg.id, "ok": False, "status": 0, "note": f"gagal: {exc}"})
    finally:
        await client.aclose()
        store.close()
    return results


__all__ = ["build_checklist"]
