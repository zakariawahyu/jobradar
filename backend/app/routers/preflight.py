"""Pre-flight checklist endpoint (local checks + optional live probe)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from app.deps import get_current_user
from app.models import User
from app.schemas import PreflightIn, PreflightOut
from app.services.workspaces import user_config
from jobradar.preflight import build_checklist

router = APIRouter(tags=["preflight"])


@router.post("/preflight", response_model=PreflightOut)
async def preflight(
    payload: PreflightIn,
    user: User = Depends(get_current_user),
) -> PreflightOut:
    profile = user.profile
    if not profile:
        return PreflightOut(
            ok=False, checks=[], error="Profil belum dibuat — unggah CV dulu."
        )
    config, _ws = user_config(user.id, profile)
    # ``build_checklist`` is synchronous and takes the live probe through
    # ``asyncio.run``; run it in a worker thread so it never tries to start a
    # new event loop while this request already runs inside one.
    result = await asyncio.to_thread(
        build_checklist, config, profile_dict=profile, live=payload.live
    )
    return PreflightOut(**result)
