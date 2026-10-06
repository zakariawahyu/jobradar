"""Tests for the stdlib-only ``.xlsx`` writer in :mod:`jobradar.xlsx`."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from jobradar.xlsx import (
    S_BAD,
    S_GOOD,
    S_HEADER,
    S_MID,
    Sheet,
    column_letter,
    score_style,
    write_xlsx,
)

REQUIRED_PARTS = (
    "[Content_Types].xml",
    "_rels/.rels",
    "docProps/app.xml",
    "xl/workbook.xml",
    "xl/_rels/workbook.xml.rels",
    "xl/styles.xml",
)


class ColumnLetterTest(unittest.TestCase):
    def test_single_and_double_letters(self):
        self.assertEqual(column_letter(1), "A")
        self.assertEqual(column_letter(26), "Z")
        self.assertEqual(column_letter(27), "AA")
        self.assertEqual(column_letter(28), "AB")
        self.assertEqual(column_letter(52), "AZ")
        self.assertEqual(column_letter(53), "BA")


class ScoreStyleTest(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(score_style(80.0), S_GOOD)
        self.assertEqual(score_style(70.0), S_GOOD)
        self.assertEqual(score_style(60.0), S_MID)
        self.assertEqual(score_style(10.0), S_BAD)


class WriteXlsxTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "out.xlsx"

    def _write(self, sheets):
        write_xlsx(self.path, sheets)
        self.assertTrue(self.path.exists())
        return zipfile.ZipFile(self.path)

    def test_parts_exist_and_are_well_formed(self):
        sheet = Sheet(
            name="Ranking",
            headers=["Judul", "Skor"],
            widths=[40, 8],
            freeze="A2",
        )
        sheet.add(["Staff Export Import", 92.5], [None, S_GOOD])
        sheet.add(["Shipping Officer", 61.0], [None, S_MID])
        with self._write([sheet]) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            for part in REQUIRED_PARTS + ("xl/worksheets/sheet1.xml",):
                self.assertIn(part, names)
            for name in names:
                ET.fromstring(archive.read(name))  # raises on malformed XML

    def test_special_characters_are_escaped_and_round_trip(self):
        raw = 'a<b>&"c'
        sheet = Sheet(name="Ranking", headers=["Catatan"])
        sheet.add([raw])
        with self._write([sheet]) as archive:
            body = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("&lt;", body)
            self.assertIn("&amp;", body)
            root = ET.fromstring(body)
            namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            texts = [node.text for node in root.iter(f"{namespace}t")]
            self.assertIn(raw, texts)

    def test_header_style_and_autofilter(self):
        sheet = Sheet(name="Ranking", headers=["A", "B"], autofilter=True)
        sheet.add(["x", "y"])
        with self._write([sheet]) as archive:
            body = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn(f's="{S_HEADER}"', body)
        self.assertIn("<autoFilter ref=", body)

    def test_autofilter_can_be_disabled(self):
        sheet = Sheet(name="Tanpa Filter", headers=["A"], autofilter=False)
        sheet.add(["x"])
        with self._write([sheet]) as archive:
            body = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertNotIn("<autoFilter", body)

    def test_sheet_names_are_sanitised_and_multiple_sheets_work(self):
        sheets = [
            Sheet(name="Bobot & Konteks", headers=["Kunci"]),
            Sheet(name="Status/Sumber:X", headers=["Sumber"]),
        ]
        for sheet in sheets:
            sheet.add(["value"])
        with self._write(sheets) as archive:
            workbook = archive.read("xl/workbook.xml").decode("utf-8")
            self.assertIn('sheetId="2"', workbook)
            self.assertIn("xl/worksheets/sheet2.xml", archive.namelist())
        self.assertNotIn("/", _sheet_name_of(workbook))

    def test_empty_sheet_list_is_rejected(self):
        with self.assertRaises(ValueError):
            write_xlsx(self.path, [])


def _sheet_name_of(workbook_xml: str) -> str:
    root = ET.fromstring(workbook_xml)
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    return root.find(f"{namespace}sheets").find(f"{namespace}sheet").get("name")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
