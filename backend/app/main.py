"""JobRadar platform API.

Run locally (from the repository root)::

    backend/.venv/bin/uvicorn app.main:app --reload --app-dir backend --port 8000

The Next.js app in ``web/`` proxies browser requests to this service, so the
browser only ever talks to the frontend origin.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import create_all, dispose
from app.queue import CrawlWorker
from app.routers import auth, crawls, health, jobs, preflight, profile

logging.basicConfig(level=logging.INFO)
settings = get_settings()
worker = CrawlWorker(settings)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await create_all()
    if settings.worker_enabled:
        await worker.start()
    try:
        yield
    finally:
        await worker.stop()
        await dispose()


app = FastAPI(
    title="JobRadar Platform API",
    version="2.0.0",
    description="Multi-user CV-driven job crawler: auth, profiles, crawl queue, results.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

api = APIRouter(prefix="/api")
for module in (auth, profile, preflight, crawls, jobs, health):
    api.include_router(module.router)
app.include_router(api)


@app.get("/")
async def root() -> dict[str, str]:
    return {"service": "jobradar-platform", "docs": "/docs", "health": "/api/health"}
