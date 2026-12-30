"""CSV cells a spreadsheet won't run as formulas.

Names in Bindarr's CSVs (what a move-over left out, the recycle bin's log)
come from other people's databases and downloads. A cell starting with
= + - @ tab or CR gets a ' in front, so Excel, LibreOffice and Sheets show it
as text instead of running it.
"""

from __future__ import annotations

_RUNS = ("=", "+", "-", "@", "\t", "\r")


def spreadsheet_cell(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in _RUNS else s


def spreadsheet_row(row) -> list[str]:
    return [spreadsheet_cell(v) for v in row]
