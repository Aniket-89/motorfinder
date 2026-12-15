import io
import json

import openpyxl
import pytest

import cli


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_motors_search_lists_matching_setups(capsys):
    code, out, _ = run(capsys, "motors", "--search", "U11 II")
    assert code == 0
    assert "U11II KV120" in out and "|" in out          # markdown table
    assert "MN801" not in out


def test_motors_search_no_match_suggests(capsys):
    code, out, _ = run(capsys, "motors", "--search", "Zorbo9")
    assert code == 1 and "No motor matches" in out


def test_ask_select_prints_shortlist(capsys):
    code, out, _ = run(capsys, "ask", "--json", '{"requirements": {"mass_kg": 10, "rotor_count": 4}}')
    assert code == 0
    assert out.startswith("# Find motors")
    assert "| Rank |" in out and "Air density" in out


def test_ask_sweep_markdown_and_excel(capsys, tmp_path):
    q = {"intent": "sweep", "motors": ["MN801-S KV120"],
         "sweep": {"variable": "altitude_m", "start": 0, "stop": 2000, "step": 1000},
         "requirements": {"mass_kg": 20, "rotor_count": 8}}
    xlsx = tmp_path / "s.xlsx"
    code, out, _ = run(capsys, "ask", "--json", json.dumps(q), "--xlsx", str(xlsx))
    assert code == 0
    assert "Hover throttle (%) @ 2000 m" in out
    assert openpyxl.load_workbook(xlsx).sheetnames == ["Results", "About"]
    assert f"Saved {xlsx}" in out


def test_ask_from_file_and_csv(capsys, tmp_path):
    qf = tmp_path / "q.json"
    qf.write_text(json.dumps({"intent": "lookup", "motors": ["U11 II"],
                              "requirements": {"mass_kg": 18, "rotor_count": 6, "altitude_m": 3000}}), encoding="utf-8")
    csv_path = tmp_path / "l.csv"
    code, out, _ = run(capsys, "ask", "--file", str(qf), "--csv", str(csv_path))
    assert code == 0 and "U11II KV120" in out
    assert csv_path.read_bytes().startswith("﻿".encode())


def test_ask_json_output_is_machine_readable(capsys):
    code, out, _ = run(capsys, "ask", "--format", "json", "--json",
                       '{"intent": "max_payload", "motors": ["U11 II"], "requirements": {"rotor_count": 4}}')
    assert code == 0
    body = json.loads(out)
    assert body["intent"] == "max_payload" and body["table"]["rows"]


@pytest.mark.parametrize("payload,needle", [
    ('{"intent": "lookup", "requirements": {}}', "name at least one motor"),
    ('{"requirements": {"mass_kg": -3}}', "mass_kg"),
    ('{not json', "not valid JSON"),
])
def test_ask_errors_are_clear_and_nonzero(capsys, payload, needle):
    code, out, err = run(capsys, "ask", "--json", payload)
    assert code == 2 and needle in err


def test_schema_lists_every_requirement_field(capsys):
    code, out, _ = run(capsys, "schema")
    assert code == 0
    for field in ("mass_kg", "altitude_m", "ambient_temp_c", "bench_ambient_c", "prop_mass_g", "intent", "sweep"):
        assert field in out
