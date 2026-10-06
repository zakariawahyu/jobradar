"""Liveness/readiness endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings
from app.db import engine
from sqlalchemy import text

router = APIRouter(tags=["meta"])


@router.get("/health")
async def health() -> dict[str, object]:
    settings = get_settings()
    db_ok = True
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - health must never raise
        db_ok = False
    return {
        "ok": db_ok,
        "database": "sqlite" if settings.is_sqlite else "postgres",
        "worker": settings.worker_enabled,
    }
