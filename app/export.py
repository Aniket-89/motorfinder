"""
Result tables -> Excel (.xlsx) and CSV.

Excel gets two sheets: "Results" (the table) and "About" (title, notes, every input,
and which columns are estimates), so a file shared on its own still says how it was made.
"""
import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


def header_label(col: dict) -> str:
    """'Hover current (A)', with '(estimated)' added for estimates; a unit already in the label isn't repeated."""
    label = col["label"]
    if col.get("unit") and f"({col['unit']})" not in label:
        label = f"{label} ({col['unit']})"
    if col.get("estimated"):
        label += " (estimated)"
    return label


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe(value):
    """Text that Excel would run as a formula gets a leading quote; numbers pass through."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _cell(value):
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value)
    elif isinstance(value, dict):
        value = "; ".join(f"{k}={v}" for k, v in value.items())
    return _safe(value)


def to_xlsx(table: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Results"
    headers = [_safe(header_label(c)) for c in table["columns"]]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in table["rows"]:
        ws.append([_cell(row.get(c["key"])) for c in table["columns"]])
    ws.freeze_panes = "A2"
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(len(h), 10) + 2, 50)

    about = wb.create_sheet("About")
    bold = Font(bold=True)
    about.append([_safe(table["title"])])
    about["A1"].font = bold
    about.append([])
    estimated = [header_label(c) for c in table["columns"] if c.get("estimated")]
    about.append(["Estimated columns", _safe(", ".join(estimated)) if estimated else "none"])
    about.append(["Data", "Interpolated from measured thrust-stand curves; never extrapolated"])
    about.append([])
    about.append(["Notes"])
    about.cell(about.max_row, 1).font = bold
    for note in table["notes"]:
        about.append([_safe(note)])
    about.append([])
    about.append(["Inputs"])
    about.cell(about.max_row, 1).font = bold
    for key, value in table["inputs"].items():
        about.append([_safe(str(key)), _cell(value)])
    about.column_dimensions["A"].width = 32
    about.column_dimensions["B"].width = 60

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_csv(table: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([_safe(header_label(c)) for c in table["columns"]])
    for row in table["rows"]:
        w.writerow(["" if row.get(c["key"]) is None else _cell(row.get(c["key"])) for c in table["columns"]])
    return buf.getvalue()
