"""A tiny, dependency-free ``.xlsx`` writer.

``openpyxl`` is not installable in every environment, but ``.xlsx`` is just a
zip of XML parts. This module writes exactly the parts Excel and LibreOffice
need: shared styles for a header row, colour-coded score cells, frozen panes,
column widths, and an autofilter.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

# cellXfs indices -----------------------------------------------------------
S_DEFAULT = 0
S_HEADER = 1
S_GOOD = 2
S_MID = 3
S_BAD = 4
S_BOLD = 5
S_WRAP = 6
S_NUM = 7
S_LINK = 8

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0"/></numFmts>
<fonts count="4">
<font><sz val="11"/><name val="Calibri"/><family val="2"/></font>
<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/><family val="2"/></font>
<font><sz val="11"/><color rgb="FF0563C1"/><u/><name val="Calibri"/><family val="2"/></font>
</fonts>
<fills count="6">
<fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFC6EFCE"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFFFEB9C"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFFFC7CE"/><bgColor indexed="64"/></patternFill></fill>
</fills>
<borders count="2">
<border><left/><right/><top/><bottom/><diagonal/></border>
<border>
<left style="thin"><color rgb="FFD9D9D9"/></left>
<right style="thin"><color rgb="FFD9D9D9"/></right>
<top style="thin"><color rgb="FFD9D9D9"/></top>
<bottom style="thin"><color rgb="FFD9D9D9"/></bottom>
<diagonal/>
</border>
</borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="9">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFill="1" applyBorder="1"/>
<xf numFmtId="0" fontId="1" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1"/>
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"/>
<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>
"""

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{sheet_overrides}
</Types>
"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>
"""

APP_PROPS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">
<Application>JobRadar</Application>
</Properties>
"""


def _escape(value: str) -> str:
    text = str(value)
    text = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
    return "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)


def column_letter(index: int) -> str:
    """1 -> A, 27 -> AA."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


@dataclass
class Sheet:
    name: str
    headers: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    styles: list[list[int | None]] = field(default_factory=list)
    widths: list[float] = field(default_factory=list)
    freeze: str = "A2"
    autofilter: bool = True

    def add(self, values: Sequence[Any], styles: Sequence[int | None] | None = None) -> None:
        self.rows.append(list(values))
        self.styles.append(list(styles) if styles else [None] * len(values))


def _sheet_xml(sheet: Sheet) -> str:
    parts: list[str] = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>']
    parts.append(
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    )
    last_col = max(1, len(sheet.headers) or max((len(r) for r in sheet.rows), default=1))
    last_row = len(sheet.rows) + (1 if sheet.headers else 0)
    parts.append(f'<dimension ref="A1:{column_letter(last_col)}{max(1, last_row)}"/>')
    parts.append(
        '<sheetViews><sheetView workbookViewId="0"'
        + (' showGridLines="0"' if False else "")
        + f'><pane ySplit="{max(0, _row_index(sheet.freeze) - 1)}" topLeftCell="{sheet.freeze}" activePane="bottomLeft" state="frozen"/>'
        + "</sheetView></sheetViews>"
    )
    parts.append('<sheetFormatPr defaultRowHeight="15"/>')

    if sheet.widths:
        cols = ['<cols>']
        for index, width in enumerate(sheet.widths, start=1):
            cols.append(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>')
        cols.append("</cols>")
        parts.append("".join(cols))

    parts.append("<sheetData>")
    row_number = 0
    if sheet.headers:
        row_number += 1
        parts.append(f'<row r="{row_number}" ht="22" customHeight="1">')
        for index, header in enumerate(sheet.headers, start=1):
            parts.append(
                f'<c r="{column_letter(index)}{row_number}" s="{S_HEADER}" t="inlineStr">'
                f"<is><t xml:space=\"preserve\">{_escape(header)}</t></is></c>"
            )
        parts.append("</row>")

    for row_index, values in enumerate(sheet.rows):
        row_number += 1
        row_styles = sheet.styles[row_index] if row_index < len(sheet.styles) else []
        parts.append(f'<row r="{row_number}">')
        for col_index, value in enumerate(values, start=1):
            style = row_styles[col_index - 1] if col_index - 1 < len(row_styles) else None
            parts.append(_cell_xml(f"{column_letter(col_index)}{row_number}", value, style))
        parts.append("</row>")
    parts.append("</sheetData>")

    if sheet.autofilter and sheet.headers:
        parts.append(
            f'<autoFilter ref="A1:{column_letter(last_col)}{max(1, last_row)}"/>'
        )
    parts.append("</worksheet>")
    return "".join(parts)


def _row_index(reference: str) -> int:
    digits = "".join(ch for ch in reference if ch.isdigit())
    return int(digits) if digits else 1


def _cell_xml(reference: str, value: Any, style: int | None) -> str:
    style_attr = f' s="{style}"' if style is not None else ""
    if value is None or value == "":
        return f'<c r="{reference}"{style_attr}/>'
    if isinstance(value, bool):
        return f'<c r="{reference}"{style_attr} t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{reference}"{style_attr}><v>{value}</v></c>'
    if isinstance(value, datetime):
        serial = (value - datetime(1899, 12, 30)).days
        return f'<c r="{reference}"{style_attr}><v>{serial}</v></c>'
    return (
        f'<c r="{reference}"{style_attr} t="inlineStr">'
        f'<is><t xml:space="preserve">{_escape(value)}</t></is></c>'
    )


def write_xlsx(path: str | Path, sheets: Sequence[Sheet]) -> Path:
    """Write ``sheets`` to ``path`` and return it."""
    if not sheets:
        raise ValueError("at least one sheet is required")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    sheet_overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    workbook_sheets = "".join(
        f'<sheet name="{_escape(_sheet_name(s.name))}" sheetId="{i}" r:id="rId{i}"/>'
        for i, s in enumerate(sheets, start=1)
    )
    workbook_rels = "".join(
        f'<Relationship Id="rId{i}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    style_rel_id = f"rId{len(sheets) + 1}"

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{workbook_sheets}</sheets></workbook>"
    )
    workbook_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{workbook_rels}"
        f'<Relationship Id="{style_rel_id}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml", CONTENT_TYPES.format(sheet_overrides=sheet_overrides)
        )
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("docProps/app.xml", APP_PROPS)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels_xml)
        archive.writestr("xl/styles.xml", STYLES_XML)
        for index, sheet in enumerate(sheets, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _sheet_xml(sheet))
    return target


def _sheet_name(name: str) -> str:
    cleaned = "".join(ch for ch in str(name) if ch not in "[]:*?/\\")
    return cleaned[:31] or "Sheet"


def score_style(score: float, good: float = 70.0, mid: float = 50.0) -> int:
    if score >= good:
        return S_GOOD
    if score >= mid:
        return S_MID
    return S_BAD


__all__ = [
    "S_BAD",
    "S_BOLD",
    "S_DEFAULT",
    "S_GOOD",
    "S_HEADER",
    "S_LINK",
    "S_MID",
    "S_NUM",
    "S_WRAP",
    "Sheet",
    "column_letter",
    "score_style",
    "write_xlsx",
]
