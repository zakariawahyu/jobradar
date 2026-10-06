"""Profile lifecycle tests."""

from __future__ import annotations

from pathlib import Path

from httpx import AsyncClient

PROFILE = {
    "name": "Test Candidate",
    "headline": "Logistics staff",
    "titles_primary": ["staff export import", "shipping officer"],
    "titles_exclude": ["manager"],
    "keywords": ["export import", "logistik"],
    "skill_groups": [{"name": "Dokumen", "weight": 3.0, "terms": ["pib", "peb"]}],
    "center": {"label": "Cawang", "lat": -6.243, "lon": 106.868, "radius_km": 12},
    "years_experience": 4.0,
}


async def test_profile_round_trip(auth_client: AsyncClient):
    res = await auth_client.put("/api/profile", json={"profile": PROFILE})
    assert res.status_code == 200, res.text
    fetched = await auth_client.get("/api/profile")
    assert fetched.json()["profile"]["name"] == "Test Candidate"


async def test_invalid_profile_is_rejected(auth_client: AsyncClient):
    res = await auth_client.put("/api/profile", json={"profile": {"center": {"lat": "x"}}})
    assert res.status_code == 422


async def test_cv_upload_extracts_profile(auth_client: AsyncClient, cv_path: Path):
    data = cv_path.read_bytes()
    res = await auth_client.post(
        "/api/cv", files={"file": ("cv.pdf", data, "application/pdf")}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["chars"] > 1000
    assert body["profile"]["name"]
    assert body["profile"]["titles_primary"]
    # The extractor now reports what is still missing so the UI can block the
    # wizard until the candidate fills it in.
    assert isinstance(body["warnings"], list)


async def test_missing_profile_needs_cv(auth_client: AsyncClient):
    res = await auth_client.post("/api/cv", files={"file": ("empty.pdf", b"", "application/pdf")})
    assert res.status_code == 400


async def test_location_geocodes_area(auth_client: AsyncClient):
    await auth_client.put("/api/profile", json={"profile": PROFILE})
    res = await auth_client.post("/api/location", json={"label": "Tebet", "radius_km": 15})
    assert res.status_code == 200
    center = res.json()["profile"]["center"]
    assert center["radius_km"] == 15
    assert center["label"].startswith("Tebet")


async def test_areas_preview(auth_client: AsyncClient):
    res = await auth_client.get("/api/areas", params={"label": "Cawang", "radius": 12})
    assert res.status_code == 200
    assert len(res.json()["areas"]) > 10
