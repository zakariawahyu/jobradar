"""Regression tests for the additive schema migrations.

A job board once returned a posting whose free-text field was longer than the
``VARCHAR(255)`` we had declared, and the crawl died with
``value too long for type character varying(255)``. These tests pin the fix:
those columns must be unbounded ``Text`` so a long posting can never fail an
insert, and the widening migration must cover every one of them.
"""

from __future__ import annotations

from sqlalchemy import Text

from app.db import _ADD_COLUMNS, _WIDEN_TO_TEXT
from app.models import CrawlJob, JobPosting

# Fields observed with long values in real postings (title/company/location...).
_EXPECTED_TEXT_COLUMNS = {
    "source_id",
    "title",
    "company",
    "url",
    "location_raw",
    "area",
    "employment_type",
    "salary_raw",
}


def test_free_text_columns_are_unbounded():
    table = JobPosting.__table__
    for column in _EXPECTED_TEXT_COLUMNS:
        assert isinstance(table.c[column].type, Text), (
            f"job_postings.{column} must be Text, not a bounded VARCHAR"
        )


def test_widen_migration_covers_free_text_columns():
    assert set(_WIDEN_TO_TEXT["job_postings"]) >= _EXPECTED_TEXT_COLUMNS


def test_additive_migrations_cover_profile_hash():
    """Existing databases need the provenance columns added, not just new ones."""
    added = {(table, column) for table, column, _ in _ADD_COLUMNS}
    assert ("job_postings", "profile_hash") in added
    assert ("crawl_jobs", "profile_hash") in added


def test_profile_hash_columns_exist_on_models():
    assert "profile_hash" in JobPosting.__table__.c
    assert "profile_hash" in CrawlJob.__table__.c
