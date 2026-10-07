"""Tests for :mod:`jobradar.textutil`."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from jobradar.textutil import (
    detect_work_mode,
    extract_years_experience,
    normalize,
    parse_age_days,
    strip_html,
    truncate,
)


class NormalizeTest(unittest.TestCase):
    def test_lowercases_and_strips_punctuation(self):
        self.assertEqual(normalize("  Tebet, Jakarta Selatan "), "tebet jakarta selatan")

    def test_removes_accents(self):
        self.assertEqual(normalize("Kebayoran Barú"), "kebayoran baru")

    def test_empty_values(self):
        for value in (None, "", "   ", "!!!"):
            self.assertEqual(normalize(value), "")

    def test_slash_is_a_separator(self):
        # "b/l" must become two tokens, otherwise "b l" terms never match.
        self.assertEqual(normalize("B/L & DO"), "b l do")


class StripHtmlTest(unittest.TestCase):
    def test_fragment_becomes_plain_text(self):
        self.assertEqual(strip_html("<p>Hello <b>world</b></p>"), "Hello world")

    def test_drops_script_and_style(self):
        text = strip_html("<style>p{color:red}</style><p>Isi</p><script>x=1</script>")
        self.assertEqual(text, "Isi")

    def test_unescapes_entities_and_blank_input(self):
        self.assertEqual(strip_html("AT&amp;T"), "AT&T")
        self.assertEqual(strip_html(None), "")


class TruncateTest(unittest.TestCase):
    def test_short_value_is_untouched(self):
        self.assertEqual(truncate("abc", 10), "abc")

    def test_long_value_gets_ellipsis(self):
        self.assertEqual(truncate("abcdef", 4), "abc\u2026")


class AgeDaysTest(unittest.TestCase):
    def test_relative_indonesian(self):
        self.assertEqual(parse_age_days("3 hari yang lalu"), 3.0)

    def test_relative_english(self):
        self.assertEqual(parse_age_days("2 weeks ago"), 14.0)

    def test_fresh_and_yesterday_tokens(self):
        self.assertEqual(parse_age_days("Diposting hari ini"), 0.25)
        self.assertEqual(parse_age_days("kemarin"), 1.0)

    def test_absolute_iso_date(self):
        now = datetime(2026, 1, 11, tzinfo=timezone.utc)
        self.assertEqual(parse_age_days("2026-01-01T00:00:00Z", now=now), 10.0)

    def test_unknown_returns_none(self):
        self.assertIsNone(parse_age_days(""))
        self.assertIsNone(parse_age_days("segera"))
        self.assertIsNone(parse_age_days(None))


class YearsExperienceTest(unittest.TestCase):
    def test_context_pattern(self):
        self.assertEqual(
            extract_years_experience("Pengalaman minimal 3 tahun di bidang ekspor"), 3.0
        )

    def test_english_context(self):
        self.assertEqual(extract_years_experience("at least 5 years experience"), 5.0)

    def test_no_signal(self):
        self.assertIsNone(extract_years_experience("Tanpa kualifikasi khusus"))
        self.assertIsNone(extract_years_experience(None))


class WorkModeTest(unittest.TestCase):
    def test_remote_wins_over_onsite(self):
        self.assertEqual(detect_work_mode("Fully remote, boleh WFH"), "remote")

    def test_wfo_is_onsite(self):
        self.assertEqual(detect_work_mode("WFO 5 hari seminggu"), "onsite")

    def test_mixed_office_and_home_is_hybrid(self):
        """An ad mentioning both kinds of day is hybrid, not fully remote."""
        self.assertEqual(
            detect_work_mode("Sistem kerja hybrid (3 hari WFO, 2 hari WFH)"), "hybrid"
        )
        self.assertEqual(detect_work_mode("WFH 2 hari, WFO 3 hari"), "hybrid")

    def test_indonesian_remote_wording(self):
        """"Kerja dari rumah" is the common Indonesian phrase for remote work.

        Remote roles are the only ones exempt from the radius filter when the
        location cannot be resolved, so missing this phrase silently drops
        every work-from-home posting.
        """
        self.assertEqual(detect_work_mode("Kerja dari rumah, jam fleksibel"), "remote")
        self.assertEqual(detect_work_mode("Bekerja dari rumah penuh waktu"), "remote")

    def test_unknown(self):
        self.assertEqual(detect_work_mode("jam kerja fleksibel"), "")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
