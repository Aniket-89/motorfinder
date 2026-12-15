import csv
import io

import openpyxl

from app.export import header_label, to_csv, to_xlsx

TABLE = {
    "title": "Sweep test",
    "columns": [
        {"key": "model", "label": "Motor", "unit": None, "estimated": False},
        {"key": "hover_current_a", "label": "Hover current", "unit": "A", "estimated": False},
        {"key": "est_max_temp_c", "label": "Max motor temperature", "unit": "°C", "estimated": True},
        {"key": "hover_throttle_pct@3000", "label": "Hover throttle (%) @ 3000 m", "unit": "%", "estimated": False},
    ],
    "rows": [
        {"setup_id": "a", "model": "U11II KV120", "hover_current_a": 12.5, "est_max_temp_c": None,
         "hover_throttle_pct@3000": "out of range"},
        {"setup_id": "b", "model": "MN801-S KV120", "hover_current_a": 9.1, "est_max_temp_c": 85.0,
         "hover_throttle_pct@3000": 71.2},
    ],
    "notes": ["3000 m: air density 0.692× sea level"],
    "inputs": {"mass_kg": 12, "rotor_count": 4, "cells_allowed": [12, 6], "weights": {"mass": 0.5}},
}


def test_header_labels_carry_unit_and_estimate():
    assert header_label(TABLE["columns"][1]) == "Hover current (A)"
    assert header_label(TABLE["columns"][2]) == "Max motor temperature (°C) (estimated)"
    assert header_label(TABLE["columns"][3]) == "Hover throttle (%) @ 3000 m"     # unit already in label


def test_xlsx_has_results_and_about_sheets():
    wb = openpyxl.load_workbook(io.BytesIO(to_xlsx(TABLE)))
    assert wb.sheetnames == ["Results", "About"]
    ws = wb["Results"]
    assert [c.value for c in ws[1]] == [header_label(c) for c in TABLE["columns"]]
    assert ws.freeze_panes == "A2"


def test_xlsx_cells_blank_or_text_never_errors():
    ws = openpyxl.load_workbook(io.BytesIO(to_xlsx(TABLE)))["Results"]
    assert ws["C2"].value is None
    assert ws["D2"].value == "out of range"
    assert ws["D3"].value == 71.2 and ws["B2"].value == 12.5


def test_xlsx_about_lists_inputs_and_notes():
    ws = openpyxl.load_workbook(io.BytesIO(to_xlsx(TABLE)))["About"]
    text = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    for key in TABLE["inputs"]:
        assert key in text
    assert "3000 m: air density 0.692× sea level" in text
    assert "12, 6" in text                                    # lists written readably, not as Python repr
    assert any("estimated" in t.lower() for t in text)


def test_csv_header_and_rows():
    rows = list(csv.reader(io.StringIO(to_csv(TABLE))))
    assert rows[0] == [header_label(c) for c in TABLE["columns"]]
    assert rows[1] == ["U11II KV120", "12.5", "", "out of range"]


EVIL = {
    "title": "=HYPERLINK(\"http://x\")",
    "columns": [{"key": "model", "label": "@SUM(A1)", "unit": None, "estimated": False},
                {"key": "v", "label": "Value", "unit": None, "estimated": False}],
    "rows": [{"model": "=cmd|' /C calc'!A0", "v": -3.5}, {"model": "+1+1", "v": "-2+3"}],
    "notes": ["-note"],
    "inputs": {"=key": "\tvalue"},
}


def test_xlsx_text_is_never_a_formula():
    wb = openpyxl.load_workbook(io.BytesIO(to_xlsx(EVIL)))
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                assert c.data_type != "f", (ws.title, c.coordinate, c.value)
                if isinstance(c.value, str):
                    assert c.value[0] not in "=+-@\t\r", (ws.title, c.coordinate, c.value)
    assert wb["Results"]["B2"].value == -3.5            # real numbers stay numbers


def test_csv_text_is_never_a_formula():
    rows = list(csv.reader(io.StringIO(to_csv(EVIL))))
    assert rows[1][0] == "'=cmd|' /C calc'!A0" and rows[1][1] == "-3.5"
    assert rows[2] == ["'+1+1", "'-2+3"]
    assert rows[0][0] == "'@SUM(A1)"
