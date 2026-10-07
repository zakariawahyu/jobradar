"""Option plumbing from the API into ``run_pipeline``.

The enrichment default is the interesting part: the dashboard omits ``enrich``
when the user never touched the wizard field, and that must mean "use the
platform default" rather than "skip the detail pass".
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services import crawler
from jobradar.pipeline import DEFAULT_ENRICH


@pytest.fixture()
def seen(monkeypatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    async def fake_run_pipeline(config: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(crawler, "run_pipeline", fake_run_pipeline)
    return captured


async def test_enrich_falls_back_to_the_platform_default(seen):
    await crawler.execute_crawl(None, {"max_keywords": 1})
    assert seen["enrich"] == DEFAULT_ENRICH


async def test_enrich_zero_disables_the_detail_pass(seen):
    await crawler.execute_crawl(None, {"enrich": 0})
    assert seen["enrich"] == 0


async def test_enrich_explicit_value_is_passed_through(seen):
    await crawler.execute_crawl(None, {"enrich": 7})
    assert seen["enrich"] == 7
