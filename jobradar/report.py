"""Report generation: CSV, XLSX, JSON and Markdown."""

from __future__ import annotations

import csv
from pathlib import Path

from jobradar.models import Job, SourceReport
from jobradar.pipeline import RunResult
from jobradar.textutil import truncate

# A portal that answered normally but had nothing to offer is not broken, so it
# must not be reported with the same word as a transport/block failure.
_FAILURE_PREFIXES = ("diblokir:", "gagal:", "error internal:", "BLOCKED")


def status_label(report: SourceReport) -> str:
    """``ok`` when jobs were found, ``gagal`` on a hard failure, else ``kosong``."""
    if report.ok:
        return "ok"
    if report.message.startswith(_FAILURE_PREFIXES):
        return "gagal"
    return "kosong"
from jobradar.xlsx import (
    S_BOLD,
    S_DEFAULT,
    S_LINK,
    S_NUM,
    S_WRAP,
    Sheet,
    score_style,
    write_xlsx,
)

RANKING_COLUMNS = [
    "No",
    "Skor",
    "Judul",
    "Perusahaan",
    "Sumber",
    "Area",
    "Jarak (km)",
    "Diposting",
    "Umur (hari)",
    "Flag",
    "Alasan",
    "Juga di",
    "URL",
    "s. Judul",
    "s. Skill",
    "s. Sektor",
    "s. Lokasi",
    "s. Level",
    "s. Fresh",
    "Lokasi asli",
    "Gaji",
    "Tipe",
]

_WIDTHS = [4, 7, 34, 26, 12, 26, 9, 14, 10, 16, 46, 12, 46, 8, 8, 8, 9, 8, 8, 28, 20, 14]


def _row(job: Job, index: int) -> tuple[list, list[int | None]]:
    breakdown = job.breakdown or {}
    values = [
        index,
        job.score,
        truncate(job.title, 120),
        truncate(job.company, 90),
        job.source,
        job.area or "",
        job.distance_km if job.distance_km is not None else "",
        job.posted_raw,
        job.posted_days if job.posted_days is not None else "",
        ", ".join(job.flags),
        " | ".join(job.reasons),
        ", ".join(job.also_on),
        job.url,
        round(breakdown.get("title", 0) * 100, 1),
        round(breakdown.get("skills", 0) * 100, 1),
        round(breakdown.get("sector", 0) * 100, 1),
        round(breakdown.get("location", 0) * 100, 1),
        round(breakdown.get("seniority", 0) * 100, 1),
        round(breakdown.get("freshness", 0) * 100, 1),
        truncate(job.location_raw, 70),
        truncate(job.salary_raw, 60),
        job.employment_type,
    ]
    styles: list[int | None] = [
        S_DEFAULT,
        score_style(job.score),
        S_BOLD,
        S_DEFAULT,
        S_DEFAULT,
        S_DEFAULT,
        S_NUM if job.distance_km is not None else S_DEFAULT,
        S_DEFAULT,
        S_DEFAULT,
        S_DEFAULT,
        S_WRAP,
        S_DEFAULT,
        S_LINK,
    ] + [S_NUM] * 6 + [S_DEFAULT, S_DEFAULT, S_DEFAULT]
    return values, styles


# --------------------------------------------------------------------------
def build_sheets(result: RunResult, top: int = 500) -> list[Sheet]:
    jobs = result.jobs[:top] if top else result.jobs

    ranking = Sheet(name="Ranking", headers=RANKING_COLUMNS, widths=_WIDTHS, freeze="C2")
    for index, job in enumerate(jobs, start=1):
        values, styles = _row(job, index)
        ranking.add(values, styles)

    sources = Sheet(
        name="Status Sumber",
        headers=["Sumber", "Nama", "Aktif", "OK", "Lowongan", "HTTP", "Di-throttle", "Cache", "Detik", "Delay akhir (s)", "Endpoint", "Catatan"],
        widths=[14, 20, 8, 6, 11, 8, 12, 8, 8, 16, 52, 60],
        freeze="A2",
    )
    for report in result.reports:
        sources.add(
            [
                report.source,
                report.name,
                "ya" if report.enabled else "tidak",
                "ya" if report.ok else "tidak",
                report.jobs_found,
                report.http_requests,
                report.throttled,
                report.from_cache,
                report.seconds,
                report.final_delay,
                truncate(report.endpoint_used, 120),
                truncate(report.message, 160),
            ],
            [S_DEFAULT] * 4 + [score_style(100 if report.ok else 0, 1, 1)] + [S_DEFAULT] * 7,
        )

    weights = Sheet(
        name="Bobot & Konteks", headers=["Kunci", "Nilai"], widths=[34, 70], freeze="A2"
    )
    for key, value in result.weights.items():
        weights.add([f"bobot: {key}", round(value, 4)])
    weights.add(["profil", result.profile_name])
    weights.add(["titik pusat", result.center])
    weights.add(["radius (km)", result.radius_km])
    weights.add(["dibuat", result.finished_at])
    weights.add(["durasi (s)", result.seconds])
    weights.add(["total lowongan lolos", len(result.jobs)])
    for note in result.notes:
        weights.add(["catatan", note])
    for source_id, state in (result.limiter or {}).items():
        weights.add(
            [
                f"limiter: {source_id}",
                f"req={state.get('requests')} throttle={state.get('throttled')} "
                f"delay={state.get('current_delay')}s x{state.get('backoff_factor')}",
            ]
        )

    return [ranking, sources, weights]


def write_xlsx_report(result: RunResult, path: str | Path, top: int = 500) -> Path:
    return write_xlsx(path, build_sheets(result, top=top))


def write_csv(result: RunResult, path: str | Path, top: int = 0) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    jobs = result.jobs[:top] if top else result.jobs
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(RANKING_COLUMNS)
        for index, job in enumerate(jobs, start=1):
            values, _ = _row(job, index)
            writer.writerow(values)
    return target


def write_markdown(result: RunResult, path: str | Path, top: int = 30) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    add = lines.append

    add(f"# JobRadar — {result.profile_name}")
    add("")
    add(
        f"**Pusat pencarian:** {result.center} · **radius** {result.radius_km:.0f} km · "
        f"**dibuat** {result.finished_at} · **durasi** {result.seconds:.1f}s"
    )
    add("")
    for note in result.notes:
        add(f"- {note}")
    add("")

    add("## Ringkasan sumber")
    add("")
    add("| Portal | Status | Lowongan | HTTP | Throttle 429 | Delay akhir | Catatan |")
    add("|---|---|---:|---:|---:|---:|---|")
    for report in result.reports:
        status = status_label(report).upper()
        add(
            f"| {report.name} | {status} | {report.jobs_found} | {report.http_requests} | "
            f"{report.throttled} | {report.final_delay:.1f}s | {truncate(report.message, 70) or '-'} |"
        )
    add("")

    add(f"## Top {min(top, len(result.jobs))} lowongan paling sesuai")
    add("")
    add("| # | Skor | Posisi | Perusahaan | Portal | Area | Jarak |")
    add("|---:|---:|---|---|---|---|---:|")
    for index, job in enumerate(result.jobs[:top], start=1):
        title = job.title.replace("|", "/")
        company = (job.company or "-").replace("|", "/")
        add(
            f"| {index} | **{job.score:.1f}** | [{title}]({job.url}) | {company} | "
            f"{job.source} | {job.area or '-'} | "
            f"{f'{job.distance_km:.1f} km' if job.distance_km is not None else '?'} |"
        )
    add("")

    add("### Detail kandidat teratas")
    add("")
    for index, job in enumerate(result.jobs[:top], start=1):
        add(f"#### {index}. {job.title} — {job.company or 'perusahaan tidak diketahui'}")
        add("")
        add(
            f"- **Skor:** {job.score:.1f} · **Portal:** {job.source}"
            + (f" · juga di: {', '.join(job.also_on)}" if job.also_on else "")
        )
        add(
            f"- **Lokasi:** {job.location_raw or '-'}"
            + (f" → {job.area}, {job.distance_km:.1f} km dari {result.center}" if job.distance_km is not None else "")
        )
        if job.salary_raw:
            add(f"- **Gaji:** {job.salary_raw}")
        if job.posted_raw:
            add(f"- **Diposting:** {job.posted_raw}")
        if job.years_required:
            add(f"- **Pengalaman diminta:** ~{job.years_required:.0f} tahun")
        if job.flags:
            add(f"- **Flag:** {', '.join(job.flags)}")
        if job.reasons:
            add("- **Kenapa cocok:** " + "; ".join(job.reasons))
        if job.url:
            add(f"- **Link:** {job.url}")
        add("")

    add("---")
    add("")
    add("_Dihasilkan oleh JobRadar. Verifikasi setiap lowongan di portal aslinya sebelum melamar._")

    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def print_summary(result: RunResult, top: int = 15) -> None:
    """Compact console output."""
    print()
    print("=" * 78)
    print(f"  {result.profile_name} -- {result.center} (radius {result.radius_km:.0f} km)")
    print("=" * 78)
    for note in result.notes:
        print(f"  {note}")
    print()
    print(f"  {'PORTAL':<16}{'STATUS':<9}{'JOBS':>6}{'HTTP':>6}{'429':>5}{'DELAY':>8}  CATATAN")
    print("  " + "-" * 74)
    for report in result.reports:
        status = status_label(report)
        print(
            f"  {report.name[:15]:<16}{status:<9}{report.jobs_found:>6}"
            f"{report.http_requests:>6}{report.throttled:>5}{report.final_delay:>7.1f}s"
            f"  {truncate(report.message, 34)}"
        )
    print()
    if result.limiter:
        print("  Adaptive delay per domain (naik saat kena 429, turun saat sehat):")
        for source_id, state in sorted(result.limiter.items()):
            print(
                f"    {source_id:<15} delay {state.get('current_delay', 0):>6.2f}s "
                f"(x{state.get('backoff_factor', 1):<5}) "
                f"req={state.get('requests', 0):<4} throttle={state.get('throttled', 0)}"
            )
        print()
    if not result.jobs:
        print("  Tidak ada lowongan lolos filter. Coba: --radius lebih besar, "
              "--include-far, atau --refresh.")
        return
    print(f"  TOP {min(top, len(result.jobs))} REKOMENDASI")
    print("  " + "-" * 74)
    for index, job in enumerate(result.jobs[:top], start=1):
        dist = f"{job.distance_km:>5.1f}km" if job.distance_km is not None else "    ?km"
        print(f"  {index:>2}. [{job.score:>5.1f}] {truncate(job.title, 44):<44} {dist}  {job.source}")
        print(f"      {truncate(job.company or '-', 44):<44} {truncate(job.area or job.location_raw or '-', 28)}")
        if job.reasons:
            print(f"      -> {truncate(job.reasons[0], 68)}")
    print()


__all__ = [
    "RANKING_COLUMNS",
    "build_sheets",
    "print_summary",
    "write_csv",
    "write_markdown",
    "write_xlsx_report",
]
