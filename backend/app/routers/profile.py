"""Profile lifecycle: read/update profile, upload CV, set location, preview areas."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas import (
    AreaOut,
    AreasResponse,
    CenterOut,
    CvOut,
    LocationIn,
    ProfileIn,
    ProfileOut,
)
from app.services.crawler import clear_postings
from app.services.cv import CvParseError, parse_cv
from app.services.workspaces import profile_template
from jobradar.config import Profile
from jobradar.cvparse import validate_profile
from jobradar.geo import Gazetteer, nearby_areas

router = APIRouter(tags=["profile"])


@router.get("/profile", response_model=ProfileOut)
async def get_profile(user: User = Depends(get_current_user)) -> ProfileOut:
    profile = user.profile
    return ProfileOut(
        profile=profile, warnings=validate_profile(profile) if profile else []
    )


@router.put("/profile", response_model=ProfileOut)
async def put_profile(
    payload: ProfileIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProfileOut:
    try:
        Profile.from_dict(payload.profile)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"profil tidak valid: {exc}") from exc
    previous = dict(user.profile or {})
    user.profile = payload.profile
    db.add(user)
    await db.commit()
    # Stored postings hold the score they earned against the *old* profile, so
    # swapping the candidate (as when a second CV is uploaded and saved) must
    # discard them instead of leaving the two profiles mixed in `/api/jobs`.
    if payload.profile != previous:
        await clear_postings(db, user.id)
    return ProfileOut(profile=payload.profile, warnings=validate_profile(payload.profile))


@router.post("/cv", response_model=CvOut)
async def upload_cv(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> CvOut:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Berkas kosong")
    try:
        parsed = parse_cv(data, profile_template())
    except CvParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    parsed["warnings"] = validate_profile(parsed.get("profile"))
    return CvOut(**parsed)


@router.post("/location", response_model=ProfileOut)
async def set_location(
    payload: LocationIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProfileOut:
    profile = dict(user.profile or {})
    previous = dict(profile)
    center = dict(profile.get("center") or {})
    label = (payload.label or center.get("label") or "").strip()
    lat, lon = payload.lat, payload.lon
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
    if payload.radius_km is not None:
        center["radius_km"] = float(payload.radius_km)
    profile["center"] = center
    user.profile = profile
    db.add(user)
    await db.commit()
    # Distance (and therefore the score) is measured from the centre, so a
    # moved centre invalidates the stored postings exactly like a new CV does.
    if profile != previous:
        await clear_postings(db, user.id)
    return ProfileOut(profile=profile, warnings=validate_profile(profile))


@router.get("/areas", response_model=AreasResponse)
async def areas(
    label: str = "",
    lat: float | None = None,
    lon: float | None = None,
    radius: float = 12.0,
    user: User = Depends(get_current_user),
) -> AreasResponse:
    resolved_label = ""
    if label and (lat is None or lon is None):
        match = Gazetteer().resolve(label)
        if match.matched and match.lat is not None and match.lon is not None:
            lat, lon = match.lat, match.lon
            resolved_label = match.area
    if lat is None or lon is None:
        center = (user.profile or {}).get("center") or {}
        lat = float(center.get("lat") or -6.2430)
        lon = float(center.get("lon") or 106.8680)
        resolved_label = resolved_label or str(center.get("label") or "")
    found = nearby_areas(lat, lon, radius)
    return AreasResponse(
        center=CenterOut(label=resolved_label, lat=lat, lon=lon, radius_km=radius),
        radius_km=radius,
        areas=[AreaOut(label=lbl, distance_km=dist) for lbl, dist in found],
    )
