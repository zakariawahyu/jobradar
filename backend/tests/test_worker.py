"""Worker test: execution, result persistence, and job listing."""

from __future__ import annotations

from httpx import AsyncClient

from app.queue import CrawlWorker
from jobradar.models import Job
from jobradar.pipeline import RunResult
from tests.test_profile import PROFILE

# A second candidate, used to prove stored scores never survive a profile swap.
OTHER_PROFILE = {
    "name": "Kandidat Lain",
    "headline": "Akuntan",
    "titles_primary": ["accounting staff"],
    "titles_exclude": [],
    "keywords": ["akuntansi"],
    "skill_groups": [{"name": "Akuntansi", "weight": 3.0, "terms": ["pajak"]}],
    "center": {"label": "Bandung", "lat": -6.9175, "lon": 107.6191, "radius_km": 20},
    "years_experience": 7.0,
}


def _one_job_result(title: str) -> RunResult:
    return RunResult(
        jobs=[
            Job(
                source="kalibrr",
                source_id=title,
                title=title,
                company="PT Contoh",
                url=f"https://example.test/{title}",
                area="Tebet, Jakarta Selatan",
                distance_km=2.0,
                score=70.0,
            )
        ],
        profile_name="Test Candidate",
        center="Cawang",
        radius_km=12.0,
        seconds=0.1,
    )


async def _crawl_with(auth_client: AsyncClient, monkeypatch, result: RunResult) -> str:
    created = await auth_client.post("/api/crawls", json={})
    crawl_id = created.json()["id"]

    async def fake_execute(config, options):  # noqa: ARG001
        return result

    monkeypatch.setattr("app.queue.execute_crawl", fake_execute)
    await CrawlWorker()._run(crawl_id)
    return crawl_id


async def test_saving_another_profile_drops_the_previous_results(
    auth_client: AsyncClient, monkeypatch
):
    """Scores belong to the profile that produced them.

    Saving another candidate's profile must not leave the first candidate's
    postings in ``/api/jobs``; otherwise the list mixes two people's criteria.
    """
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    await _crawl_with(auth_client, monkeypatch, _one_job_result("Staff Export Import"))
    assert (await auth_client.get("/api/jobs")).json()["meta"]["total_jobs"] == 1

    res = await auth_client.put("/api/profile", json={"profile": OTHER_PROFILE})
    assert res.status_code == 200, res.text

    body = (await auth_client.get("/api/jobs")).json()
    assert body["meta"]["total_jobs"] == 0, [j["title"] for j in body["jobs"]]
    assert body["jobs"] == []

    # The next crawl shows only what the new profile matched.
    await _crawl_with(auth_client, monkeypatch, _one_job_result("Accounting Staff"))
    body = (await auth_client.get("/api/jobs")).json()
    assert [job["title"] for job in body["jobs"]] == ["Accounting Staff"]


async def test_saving_the_same_profile_keeps_the_results(
    auth_client: AsyncClient, monkeypatch
):
    """A no-op save (the wizard re-submits the profile) must not wipe results."""
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    await _crawl_with(auth_client, monkeypatch, _one_job_result("Staff Export Import"))

    res = await auth_client.put("/api/profile", json={"profile": PROFILE})
    assert res.status_code == 200, res.text
    body = (await auth_client.get("/api/jobs")).json()
    assert body["meta"]["total_jobs"] == 1


async def _stored_hash(auth_client: AsyncClient, crawl_id: str) -> tuple[str, set[str]]:
    """Read the profile_hash stamped on a crawl and its postings."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import CrawlJob, JobPosting

    async with SessionLocal() as db:
        crawl = await db.get(CrawlJob, crawl_id)
        rows = (
            (await db.execute(select(JobPosting).where(JobPosting.crawl_id == crawl_id)))
            .scalars()
            .all()
        )
    return str(crawl.profile_hash), {row.profile_hash for row in rows}


async def test_crawl_stamps_the_profile_fingerprint(auth_client: AsyncClient, monkeypatch):
    """Every stored result carries the fingerprint of the profile that scored it."""
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    crawl_id = await _crawl_with(auth_client, monkeypatch, _one_job_result("Staff Export Import"))

    crawl_hash, row_hashes = await _stored_hash(auth_client, crawl_id)
    assert crawl_hash, "crawl_jobs.profile_hash must be set"
    assert row_hashes == {crawl_hash}, row_hashes


async def test_jobs_hide_rows_from_a_previous_profile(auth_client: AsyncClient, monkeypatch):
    """Rows scored against another profile are hidden, and counted, not shown.

    This covers the cases ``clear_postings`` cannot: legacy rows written before
    the rule existed, and rows written by a crawl that was still running when
    the profile changed.
    """
    from app.db import SessionLocal
    from app.models import JobPosting

    await auth_client.put("/api/profile", json={"profile": PROFILE})
    await _crawl_with(auth_client, monkeypatch, _one_job_result("Staff Export Import"))
    user_id = (await auth_client.get("/api/auth/me")).json()["user"]["id"]

    # A leftover row from an earlier candidate, with a non-matching hash.
    async with SessionLocal() as db:
        db.add(
            JobPosting(
                id=f"{user_id}:legacy-1",
                user_id=user_id,
                crawl_id="legacy",
                job_id="legacy-1",
                profile_hash="deadbeef",
                title=".NET Developer",
                score=99.0,
                passed_filter=True,
            )
        )
        await db.commit()

    body = (await auth_client.get("/api/jobs")).json()
    assert [job["title"] for job in body["jobs"]] == ["Staff Export Import"]
    assert body["meta"]["total_jobs"] == 1
    assert body["meta"]["stale_jobs"] == 1


async def test_worker_persists_results_and_finishes(auth_client: AsyncClient, monkeypatch):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    created = await auth_client.post("/api/crawls", json={"max_keywords": 1})
    crawl_id = created.json()["id"]

    result = RunResult(
        jobs=[
            Job(
                source="kalibrr",
                source_id="1",
                title="Staff Export Import",
                company="PT Forwarding",
                url="https://example.test/1",
                area="Tebet, Jakarta Selatan",
                distance_km=2.2,
                score=77.5,
                breakdown={"title": 0.9, "skills": 0.8},
                reasons=["mirip dengan 'staff export import'"],
                flags=["dekat"],
            )
        ],
        profile_name="Test Candidate",
        center="Cawang",
        radius_km=12.0,
        finished_at="2026-01-01T00:00:00+00:00",
        seconds=0.5,
        notes=["1 unik -> 1 lolos filter"],
    )

    async def fake_execute(config, options):  # noqa: ARG001
        return result

    monkeypatch.setattr("app.queue.execute_crawl", fake_execute)

    await CrawlWorker()._run(crawl_id)

    finished = await auth_client.get(f"/api/crawls/{crawl_id}")
    assert finished.json()["status"] == "done"
    assert finished.json()["result_count"] == 1

    jobs = await auth_client.get("/api/jobs")
    body = jobs.json()
    assert body["meta"]["total_jobs"] == 1
    assert body["meta"]["crawl_id"] == crawl_id
    assert body["jobs"][0]["title"] == "Staff Export Import"
    assert body["jobs"][0]["score"] == 77.5


async def test_worker_keeps_raw_postings_separate(auth_client: AsyncClient, monkeypatch):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    created = await auth_client.post("/api/crawls", json={})
    crawl_id = created.json()["id"]

    kept = Job(
        source="kalibrr",
        source_id="1",
        title="Staff Export Import",
        company="PT Forwarding",
        distance_km=3.0,
        score=80.0,
    )
    dropped = Job(
        source="glints",
        source_id="2",
        title="Sales Manager",
        company="PT Retail",
        distance_km=45.0,
        score=40.0,
        flags=["di luar radius"],
    )
    result = RunResult(
        jobs=[kept],
        all_jobs=[kept, dropped],
        profile_name="Test Candidate",
        radius_km=12.0,
        seconds=0.2,
    )

    async def fake_execute(config, options):  # noqa: ARG001
        return result

    monkeypatch.setattr("app.queue.execute_crawl", fake_execute)
    await CrawlWorker()._run(crawl_id)

    body = (await auth_client.get("/api/jobs")).json()
    assert body["meta"]["total_jobs"] == 2
    assert body["meta"]["passed_jobs"] == 1
    flags = {job["title"]: job["passed_filter"] for job in body["jobs"]}
    assert flags["Staff Export Import"] is True
    assert flags["Sales Manager"] is False


async def test_worker_marks_errors(auth_client: AsyncClient, monkeypatch):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    created = await auth_client.post("/api/crawls", json={})
    crawl_id = created.json()["id"]

    async def boom(config, options):  # noqa: ARG001
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr("app.queue.execute_crawl", boom)

    await CrawlWorker()._run(crawl_id)

    finished = await auth_client.get(f"/api/crawls/{crawl_id}")
    assert finished.json()["status"] == "error"
    assert "pipeline exploded" in finished.json()["error"]
