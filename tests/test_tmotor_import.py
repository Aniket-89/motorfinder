import math

import pandas as pd
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import tmotor_import as t  # noqa: E402
from app.ingest.csv_import import parse_prop_size, parse_table  # noqa: E402

SPEC_HTML = """
<table><tr><td>Technical Parameters</td><td>Technical Parameters</td><td>Technical Parameters</td><td>Technical Parameters</td></tr>
<tr><td>KV Value</td><td>110</td><td>Idle Current (20V)</td><td>3.5A</td></tr>
<tr><td>Max Power (180s)</td><td>2800W</td><td>Internal Resistance</td><td>12mΩ</td></tr>
<tr><td>Rated Voltage (Lipo)</td><td>6-14S</td><td>Peak Current</td><td>152A</td></tr>
<tr><td>Package Weight</td><td>1500g</td><td>Motor Weight (Incl. Cable)</td><td>1040g</td></tr></table>
"""

TEST_HTML = """
<table><tr><td>Type</td><td>Propeller</td><td>Throttle</td><td>Voltage (V)</td><td>Thrust (g)</td><td>Current (A)</td>
<td>RPM</td><td>Power (W)</td><td>Effciency (g/W)</td><td>Operating Temperature (°C)</td></tr>
<tr><td>MN9 KV110</td><td>G36x11.5</td><td>40%</td><td>50</td><td>4000</td><td>8</td><td>2000</td><td>400</td><td>10.00</td><td>70℃</td></tr>
<tr><td>MN9 KV110</td><td>G36x11.5</td><td>70%</td><td>50</td><td>9000</td><td>25</td><td>3000</td><td>1250</td><td>7.20</td><td>70℃</td></tr>
<tr><td>MN9 KV110</td><td>G36x11.5</td><td>100%</td><td>50</td><td>14000</td><td>50</td><td>3800</td><td>2500</td><td>5.60</td><td>70℃</td></tr>
<tr><td colspan="10">Notes: Motor temperature is the surface temperature at 100% throttle running 10 min.</td></tr></table>
"""


def test_spec_table_kv_value_and_cell_range():
    [spec] = t.spec_tables(SPEC_HTML)
    assert spec["kv"] == 110 and spec["mass_g"] == 1040 and spec["max_current_a"] == 152
    assert spec["max_power_w"] == 2800 and (spec["cells_min"], spec["cells_max"]) == (6, 14)


def test_duplicate_kv_labels_are_not_guessed():
    specs = t.spec_tables(SPEC_HTML + SPEC_HTML.replace("1040g", "990g"))
    assert all(s.get("ambiguous") for s in specs)


def test_footnote_rows_are_dropped():
    rows = t.html_rows(TEST_HTML, "MN9", t.spec_tables(SPEC_HTML))
    assert len(rows) == 3 and rows["throttle_pct"].tolist() == [40, 70, 100]
    assert rows["temp_c"].tolist() == [70, 70, 70]


def test_transcription_check_catches_misread_and_allows_confirmed_source_error():
    good = {"url": "u", "motors": [{"model": "M KV1", "kv": 1}], "rows": [
        {"model": "M KV1", "prop": "P", "throttle_pct": 50, "voltage_v": 20, "current_a": 2, "power_w": 40, "thrust_g": 400, "rpm": 100, "efficiency_gw": 10},
        {"model": "M KV1", "prop": "P", "throttle_pct": 75, "voltage_v": 20, "current_a": 3, "power_w": 60, "thrust_g": 600, "rpm": 150, "efficiency_gw": 10},
        {"model": "M KV1", "prop": "P", "throttle_pct": 100, "voltage_v": 20, "current_a": 5, "power_w": 100, "thrust_g": 800, "rpm": 200, "efficiency_gw": 8}]}
    assert t.check_transcription(good) == []
    misread = {**good, "rows": [dict(good["rows"][0], current_a=7)] + good["rows"][1:]}
    assert any("V×I" in p for p in t.check_transcription(misread))
    confirmed = {**misread, "rows": [dict(misread["rows"][0], as_published=True)] + misread["rows"][1:]}
    assert t.check_transcription(confirmed) == []


def test_prop_size_short_names():
    dia, pitch = parse_prop_size("P12")
    assert dia == 12.0 and math.isnan(pitch)
    assert parse_prop_size("T-MOTOR G26*8.5") == (26.0, 8.5)
    assert parse_prop_size("MF2211") is None


def test_two_voltages_keep_the_near_nominal_sweep():
    csv = "Type,Propeller,Throttle (%),Voltage (V),Thrust (g),Current (A)\n" + "\n".join(
        [f"M KV1,G32*11,{p},44.0,{p * 100},{p / 10}" for p in (40, 70, 100)] +
        [f"M KV1,G32*11,{p},49.8,{p * 130},{p / 8}" for p in (40, 70, 100)])
    r = parse_table(csv, "x.csv", {"manufacturer": "X"}, repair=False)
    assert len(r.points) == 3 and set(r.points["voltage_v"]) == {44.0}
    assert any("kept 44.0 V" in n for n in r.notes)


def _rows(*sweeps):
    return pd.DataFrame([dict(model="M KV1", prop=p, voltage_v=v, throttle_pct=t, current_a=i,
                              power_w=round(v * i, 2), thrust_g=g)
                         for p, v, steps in sweeps for t, i, g in steps])


def test_sweeps_split_on_throttle_reset_not_on_measured_voltage():
    steps = [(50, 2, 400), (75, 4, 700), (100, 6, 900)]
    rows = _rows(("P", 22.2, steps), ("P", 25.2, steps))
    rows.loc[1, "voltage_v"] = 22.0  # measured per row
    assert t.sweep_ids(rows).tolist() == [1, 1, 1, 2, 2, 2]


def test_broken_published_rows_are_dropped_but_bad_efficiency_is_kept():
    rows = _rows(("P", 20, [(50, 2, 400), (65, 3, 550), (85, 0.5, 700), (100, 6, 900)]))
    rows["as_published"] = [False, True, True, False]
    rows.loc[1, "efficiency_gw"] = 99.0  # only the efficiency column is wrong: harmless
    assert t.broken_rows(rows).tolist() == [False, False, True, False]
