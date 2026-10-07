"""JobRadar command line interface."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from jobradar import __version__
from jobradar.cache import Store
from jobradar.config import AppConfig, load_config
from jobradar.geo import nearby_areas
from jobradar.http.client import BlockedError, FetchError, PoliteClient
from jobradar.models import Job, SourceReport
from jobradar.pipeline import RunResult, run_pipeline, select_sources, write_json
from jobradar.report import print_summary, write_csv, write_markdown, write_xlsx_report
from jobradar.sources.generic import build_source


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobradar",
        description="Agregasi & ranking lowongan kerja Indonesia berdasarkan CV, dengan filter jarak dari Cawang.",
    )
    parser.add_argument("--version", action="version", version=f"jobradar {__version__}")
    parser.add_argument(
        "--config-dir", default="config", help="folder berisi profile.yaml & sources.yaml"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="log detail per request")

    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="crawl semua portal lalu ranking")
    _add_common(run)
    run.add_argument("--top", type=int, default=15, help="jumlah rekomendasi di konsol/laporan")
    run.add_argument("--min-score", type=float, default=0.0, help="buang skor di bawah ini")
    run.add_argument(
        "--enrich",
        type=int,
        default=0,
        metavar="N",
        help="ambil halaman detail N lowongan teratas yang deskripsinya tipis, lalu skor ulang",
    )
    run.add_argument("--no-reports", action="store_true", help="jangan tulis file output")

    diag = sub.add_parser("diagnose", help="probe tiap portal & laporkan status endpoint")
    _add_common(diag)
    diag.add_argument("--all", action="store_true", help="termasuk portal yang default OFF")

    rep = sub.add_parser("report", help="bangun ulang laporan dari hasil JSON")
    rep.add_argument("--input", default="data/out/jobs.json")
    rep.add_argument("--out-dir", default="data/out")
    rep.add_argument("--top", type=int, default=30)
    rep.add_argument(
        "--config-dir",
        default="config",
        help="dipakai untuk fallback ke riwayat SQLite bila --input tidak ada",
    )

    areas = sub.add_parser("areas", help="daftar area dalam radius dari titik pusat")
    _add_common(areas)
    areas.add_argument("--limit", type=int, default=40)

    cache = sub.add_parser("cache", help="lihat/bersihkan cache HTTP + riwayat lowongan")
    cache.add_argument("--config-dir", default=None)
    cache.add_argument("--clear", metavar="PREFIX", nargs="?", const="", help="hapus entri cache")
    cache.add_argument("--vacuum", action="store_true")
    cache.add_argument("--purge-jobs", action="store_true")

    serve = sub.add_parser("serve", help="jalankan dashboard web lokal (multi-user)")
    serve.add_argument("--data", default="data/out/jobs.json")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--open", action="store_true", help="buka browser otomatis")
    serve.add_argument(
        "--users-db",
        default="data/users.db",
        help="SQLite berisi akun & sesi dashboard",
    )
    serve.add_argument(
        "--user-data",
        default="data",
        help="folder induk workspace per user (default: data/users/<id>)",
    )
    serve.add_argument(
        "--no-auth",
        action="store_true",
        help="matikan login/register dan pakai mode single-user lama",
    )

    return parser


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sources", help="hanya portal ini, dipisah koma (mis. glints,dealls)")
    parser.add_argument("--radius", type=float, help="override radius km dari titik pusat")
    parser.add_argument("--include-far", action="store_true", help="jangan buang lowongan di luar radius")
    parser.add_argument("--keywords", type=int, default=5, help="jumlah keyword per portal")
    parser.add_argument("--max-pages", type=int, help="halaman maksimum per keyword per portal")
    parser.add_argument("--allow-risky", action="store_true", help="aktifkan portal berisiko tinggi (LinkedIn, Indeed)")
    parser.add_argument("--refresh", action="store_true", help="abaikan cache HTTP")


def _load(args: argparse.Namespace) -> AppConfig:
    config_dir = getattr(args, "config_dir", None) or "config"
    overrides = {}
    if getattr(args, "radius", None):
        overrides["radius_km"] = args.radius
    return load_config(config_dir, **overrides)


# --------------------------------------------------------------------------
async def _cmd_run(args: argparse.Namespace) -> int:
    config = _load(args)
    only = [s.strip() for s in args.sources.split(",")] if args.sources else None

    if args.verbose:
        print(f"  profil    : {config.profile.name}")
        print(f"  pusat     : {config.profile.center_label} ({config.profile.center_lat}, {config.profile.center_lon})")
        print(f"  radius    : {config.profile.radius_km} km")
        selected = select_sources(config, only, args.allow_risky)
        print(f"  portal    : {', '.join(s.id for s in selected) or '(tidak ada)'}")
        print()

    result = await run_pipeline(
        config,
        only=only,
        include_far=args.include_far,
        max_keywords=args.keywords,
        max_pages=args.max_pages,
        allow_risky=args.allow_risky,
        refresh=args.refresh,
        verbose=args.verbose,
        min_score=args.min_score,
        enrich=args.enrich,
    )

    print_summary(result, top=args.top)

    if not args.no_reports:
        out_dir = Path(config.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        files = [
            write_csv(result, out_dir / "jobs.csv"),
            write_xlsx_report(result, out_dir / "jobs.xlsx"),
            write_markdown(result, out_dir / "laporan.md", top=args.top),
            write_json(result, out_dir / "jobs.json"),
        ]
        print("  Output:")
        for path in files:
            print(f"    {path}")
        print()
    return 0


async def _cmd_diagnose(args: argparse.Namespace) -> int:
    config = _load(args)
    only = [s.strip() for s in args.sources.split(",")] if args.sources else None
    sources = select_sources(config, only, allow_risky=True) if not args.all else [
        s for s in config.sources if not only or s.id in only
    ]

    store = Store(config.cache_path)
    client = PoliteClient(store, ua_pool=config.user_agent_pool, verbose=False)
    print()
    print("  DIAGNOSE PORTAL — satu request probe per endpoint kandidat")
    print("  " + "=" * 74)

    rows: list[dict[str, object]] = []
    try:
        for cfg in sources:
            enabled = "ON " if cfg.enabled else "OFF"
            print(f"\n  [{enabled}] {cfg.name} ({cfg.id}) engine={cfg.engine} risk={cfg.risk}")
            session = client.session_for(cfg)
            adapter = build_source(
                cfg,
                session,
                config.profile,
                max_keywords=len(config.profile.keywords) or 1,
                max_pages=1,
                verbose=False,
            )
            # ``search`` semantics differ per portal: a phrase that matches on
            # one board can be a literal miss on the next. Sweep the keywords
            # so a narrow first keyword does not make a live portal look dead.
            keywords = adapter.keywords() or ["export import"]
            # Portals that gate their API behind a session/CSRF token need the
            # warm-up before any probe can succeed.
            await adapter.prepare()

            if not cfg.endpoints:
                print("      - tidak ada endpoint kandidat dikonfigurasi")
                rows.append(_diag_row(cfg, "", 0, 0, "tidak ada endpoint"))
                continue

            verdict = "tidak ada endpoint berhasil"
            for endpoint in cfg.endpoints:
                label = endpoint.note or endpoint.url
                headers = {**adapter.warmup_headers, **(endpoint.headers or {})}
                found, how, keyword = 0, "", keywords[0]
                url = adapter.render(endpoint.url, keyword=keyword, page_index=0)
                status, from_cache, size, error = 0, False, 0, ""
                for keyword in keywords:
                    params = adapter.render_params(
                        endpoint.params, keyword=keyword, page_index=0
                    )
                    url = adapter.render(endpoint.url, keyword=keyword, page_index=0)
                    try:
                        if endpoint.method.upper() == "POST":
                            body = {
                                k: adapter.render(v, keyword=keyword, page_index=0)
                                for k, v in (endpoint.json_body or {}).items()
                            }
                            resp = await session.post(
                                url, json_body=body, params=params, headers=headers
                            )
                        else:
                            resp = await session.get(
                                url, params=params, headers=headers
                            )
                    except BlockedError as exc:
                        error = f"BLOCKED ({exc})"
                        break
                    except FetchError as exc:
                        error = f"gagal ({exc})"
                        break
                    status = resp.status
                    from_cache = resp.from_cache
                    size = len(resp.text)
                    if not resp.ok:
                        error = f"HTTP {resp.status} from {url}"
                        break
                    if cfg.engine in ("nextdata", "html"):
                        jobs, how = adapter.parse_page(resp.text)
                        found = len(jobs)
                    if found == 0:
                        from jobradar.sources.extract import find_items, maybe_json

                        payload = maybe_json(resp.text)
                        if payload is not None:
                            items, path = find_items(
                                payload,
                                list(endpoint.item_paths) + list(cfg.item_paths),
                            )
                            found = len(items)
                            how = f"json:{path}" if found else "json (kosong)"
                    if found:
                        break
                if error and not status:
                    print(f"      x {label}: {error}")
                    verdict = error
                    continue
                marker = "v" if found else "x"
                print(
                    f"      {marker} {label}: HTTP {status} "
                    f"{'cache' if from_cache else 'live'} {size:>7} bytes "
                    f"-> {found} item {how} (keyword={keyword!r})"
                )
                rows.append(_diag_row(cfg, url, status, found, how))
                if found:
                    verdict = "OK"
                    break
                if status in (401, 403, 429, 999):
                    verdict = f"HTTP {status} (butuh header/session/proxy berbeda)"
                elif error:
                    verdict = error
            print(f"      => {verdict}")
    finally:
        await client.aclose()
        store.close()

    print()
    print("  " + "=" * 74)
    print("  Ringkasan:")
    for row in rows:
        print(
            f"    {row['source']:<14} HTTP {row['status']:>4}  item={row['found']:>3}  {row['how'][:40]}"
        )
    print()
    print("  Portal yang gagal dengan HTTP 403/429 memerlukan header, sesi, atau browser")
    print("  sungguhan. Jalankan ulang dengan -v untuk log per request, atau naikkan")
    print("  max_delay/http.base_delay di config/sources.yaml untuk portal tersebut.")
    print()
    return 0


def _diag_row(cfg, url: str, status: int, found: int, how: str) -> dict[str, object]:
    return {"source": cfg.id, "url": url, "status": status, "found": found, "how": how}


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.input)
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        result = _result_from_dict(payload)
    else:
        result = _result_from_store(args.config_dir)
        if result is None:
            print(f"  file tidak ditemukan: {path}", file=sys.stderr)
            print(
                "  dan riwayat SQLite masih kosong. Jalankan `python3 -m jobradar run` dulu.",
                file=sys.stderr,
            )
            return 1
        print(f"  {path} tidak ada -> laporan dibangun dari riwayat SQLite")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"  csv   -> {write_csv(result, out_dir / 'jobs.csv')}")
    print(f"  xlsx  -> {write_xlsx_report(result, out_dir / 'jobs.xlsx')}")
    print(f"  md    -> {write_markdown(result, out_dir / 'laporan.md', top=args.top)}")
    print_summary(result, top=min(args.top, 15))
    return 0


def _result_from_dict(payload: dict) -> RunResult:
    meta = payload.get("meta", {})
    return RunResult(
        jobs=[Job.from_dict(item) for item in payload.get("jobs", [])],
        reports=[_report_from_dict(item) for item in payload.get("sources", [])],
        limiter=payload.get("limiter", {}),
        cache=payload.get("cache", {}),
        profile_name=str(meta.get("profile", "")),
        center=str(meta.get("center", "")),
        radius_km=float(meta.get("radius_km", 0)),
        finished_at=str(meta.get("generated_at", "")),
        seconds=float(meta.get("seconds", 0)),
        weights=meta.get("weights", {}),
        notes=[str(n) for n in meta.get("notes", [])],
    )


def _result_from_store(config_dir: str) -> RunResult | None:
    """Rebuild a report from the job history ``run`` persists in SQLite.

    Keeps ``report`` useful after the JSON output has been deleted or when the
    crawler ran on another machine: the store already holds every scored job.
    """
    from jobradar.scoring import Ranker

    config = load_config(config_dir)
    store = Store(config.cache_path)
    try:
        if not store.job_count():
            return None
        jobs = [Job.from_dict(item) for item in store.all_jobs()]
        cache = store.cache_stats()
        cache_path = config.cache_path
    finally:
        store.close()
    profile = config.profile
    return RunResult(
        jobs=jobs,
        reports=[],
        cache=cache,
        profile_name=profile.name,
        center=profile.center_label,
        radius_km=profile.radius_km,
        finished_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        seconds=0.0,
        weights=Ranker.from_profile(profile).effective_weights(),
        notes=[f"{len(jobs)} lowongan dari riwayat SQLite ({cache_path})"],
    )


def _report_from_dict(payload: dict) -> SourceReport:
    known = set(SourceReport.__dataclass_fields__)  # type: ignore[attr-defined]
    return SourceReport(**{k: v for k, v in payload.items() if k in known})


def _cmd_areas(args: argparse.Namespace) -> int:
    config = _load(args)
    profile = config.profile
    areas = nearby_areas(profile.center_lat, profile.center_lon, profile.radius_km)
    print()
    print(f"  Titik pusat : {profile.center_label} ({profile.center_lat}, {profile.center_lon})")
    print(f"  Radius      : {profile.radius_km:.0f} km")
    print(f"  Area terdeteksi dalam radius: {len(areas)}")
    print()
    for label, distance in areas[: args.limit]:
        print(f"    {distance:>6.1f} km  {label}")
    if len(areas) > args.limit:
        print(f"    ... dan {len(areas) - args.limit} area lain")
    print()
    return 0


def _cmd_cache(args: argparse.Namespace) -> int:
    config = load_config(args.config_dir or "config")
    store = Store(config.cache_path)
    try:
        if args.clear is not None:
            removed = store.invalidate_http(args.clear)
            print(f"  {removed} entri cache dihapus (prefix={args.clear or 'semua'!r})")
        if args.purge_jobs:
            removed = store.purge_jobs()
            print(f"  riwayat lowongan dikosongkan ({removed} baris)")
        if args.vacuum:
            store.vacuum()
            print("  vacuum selesai")
        print(f"  path        : {config.cache_path}")
        print(f"  cache       : {store.cache_stats()}")
        print(f"  lowongan    : {store.job_count()}")
    finally:
        store.close()
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from jobradar.dashboard import serve

    return serve(
        args.data,
        host=args.host,
        port=args.port,
        open_browser=args.open,
        config_dir=args.config_dir,
        users_db=None if args.no_auth else args.users_db,
        user_data_dir=args.user_data,
    )


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return asyncio.run(_cmd_run(args))
        if args.command == "diagnose":
            return asyncio.run(_cmd_diagnose(args))
        if args.command == "report":
            return _cmd_report(args)
        if args.command == "areas":
            return _cmd_areas(args)
        if args.command == "cache":
            return _cmd_cache(args)
        if args.command == "serve":
            return _cmd_serve(args)
    except KeyboardInterrupt:
        print("\n  dibatalkan oleh pengguna", file=sys.stderr)
        return 130
    parser.print_help()
    return 2


__all__ = ["main"]
