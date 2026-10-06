"""Tests for :mod:`jobradar.report` status labelling."""

from __future__ import annotations

import unittest

from jobradar.models import SourceReport
from jobradar.report import status_label


class StatusLabelTest(unittest.TestCase):
    """A portal that answered but found nothing is not a failed portal."""

    def test_jobs_found_is_ok(self):
        report = SourceReport(source="a", name="A", ok=True, jobs_found=3)
        self.assertEqual(status_label(report), "ok")

    def test_empty_but_healthy_is_kosong(self):
        report = SourceReport(
            source="tia",
            name="Tech in Asia",
            ok=False,
            jobs_found=0,
            message="endpoint answered with valid JSON but no matching records",
        )
        self.assertEqual(status_label(report), "kosong")

    def test_no_message_at_all_is_kosong(self):
        report = SourceReport(source="a", name="A", ok=False, message="no matches")
        self.assertEqual(status_label(report), "kosong")

    def test_block_and_fetch_errors_are_gagal(self):
        for message in (
            "diblokir: linkedin: HTTP 403 (blocked)",
            "gagal: dealls: ConnectError: name or service not known",
            "error internal: KeyError: 'title'",
        ):
            with self.subTest(message=message):
                report = SourceReport(source="a", name="A", ok=False, message=message)
                self.assertEqual(status_label(report), "gagal")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
