import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.data import load_catalog  # noqa: E402
from app.ingest import staging  # noqa: E402
from app.ingest.checks import check_batch  # noqa: E402
from app.ingest.csv_import import (ImportProblem, infer_cells, parse_table, repair_autofill,  # noqa: E402
                                   split_header)

LEGACY = ROOT / "legacy" / "motors_data_original.csv"
STAND_LOG = ROOT / "tests" / "fixtures" / "stand_log_7010_24in.csv"
STAND_META = {"manufacturer": "Test Bench", "model": "Bench 7010 KV135", "prop": "24x7.2", "mass_g": 300, "max_current_a": 45}


def codes(issues, level=None):
    return {i["code"] for i in issues if level is None or i["level"] == level}


def test_split_header_units():
    assert split_header("Thrust (kgf)") == ("thrust", "kgf")
    assert split_header("Current [mA]") == ("current", "ma")
    assert split_header("Operating Temperature (℃)")[1] == "°c"
    assert split_header("RPM") == ("rpm", None)


def test_infer_cells():
    assert infer_cells(48.0) == 12
    assert infer_cells(99.4) == 24
    assert infer_cells(22.2) == 6
    assert infer_cells(25.2) == 6


def test_autofill_repair_collapses_runs_only():
    s = pd.Series(["KV120", "KV121", "KV122", "KV120", "KV121", "X", "Y"])
    fixed, reps = repair_autofill(s, "Type")
    assert fixed.tolist() == ["KV120"] * 3 + ["KV120", "KV121", "X", "Y"]   # a 2-row run is left alone
    assert len(reps) == 1


def test_legacy_file_matches_hand_repair():
    r = parse_table(LEGACY.read_text(encoding="utf-8"), LEGACY.name, {"manufacturer": "T-Motor"})
    assert sorted(r.motors["model"]) == ["U11-II KV120", "U13 II KV65", "U13II KV130"]
    setups = r.points.groupby(["motor_id", "prop", "cells"]).size()
    assert len(setups) == 6 and len(r.points) == 89
    kv65 = r.points[r.points.motor_id == "t-motor-u13-ii-kv65"]
    assert set(kv65["prop"]) == {"G30*10.5", "G32*11"} and set(kv65["cells"]) == {24}
    assert any("autofill" in n for n in r.notes)
    assert not codes(check_batch(r.motors, r.points), "error")


def test_stand_log_units_and_averaging():
    r = parse_table(STAND_LOG.read_text(encoding="utf-8"), STAND_LOG.name, STAND_META)
    p = r.points.sort_values("throttle_pct")
    assert p["throttle_pct"].tolist()[0] == pytest.approx(30)         # 1300 µs
    assert p["thrust_g"].iloc[0] == pytest.approx(1108, rel=0.02)      # kgf -> g, sign flipped
    assert len(p) == 13                                                 # 4 samples per step averaged
    assert set(p["cells"]) == {12} and p["prop_diameter_in"].iloc[0] == 24
    assert r.motors["mass_g"].iloc[0] == 300
    assert not check_batch(r.motors, r.points)


def test_missing_columns_explain_what_to_do():
    with pytest.raises(ImportProblem, match="throttle"):
        parse_table("a,b\n1,2\n", "x.csv", {"manufacturer": "X"})
    with pytest.raises(ImportProblem, match="propeller"):
        parse_table("Throttle,Thrust (g),Current (A),Voltage (V)\n50,1000,5,22\n", "x.csv", {"manufacturer": "X", "model": "M"})


def _csv(rows, header="Throttle (%),Thrust (g),Current (A),Voltage (V)"):
    return header + "\n" + "\n".join(",".join(map(str, r)) for r in rows)


def test_checks_catch_kg_thrust_and_dips():
    meta = {"manufacturer": "X", "model": "M1", "prop": "20x6", "kv": 100}
    kg = parse_table(_csv([(50, 2.1, 10, 48), (75, 3.9, 20, 48), (100, 5.8, 35, 48)], "Throttle (%),Thrust,Current (A),Voltage (V)"), "k.csv", meta)
    assert "thrust_units" in codes(check_batch(kg.motors, kg.points), "error")
    dip = parse_table(_csv([(50, 2100, 10, 48), (75, 1900, 20, 48), (100, 5800, 35, 48)]), "d.csv", meta)
    assert "thrust_not_increasing" in codes(check_batch(dip.motors, dip.points), "error")


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    shutil.copytree(ROOT / "legacy" / "tmotor_legacy", d / "tmotor_legacy")
    return d


def test_stage_approve_and_reject_roundtrip(data_dir):
    text = STAND_LOG.read_text(encoding="utf-8")
    r = parse_table(text, STAND_LOG.name, STAND_META)
    bid = staging.create_batch(r, text.encode(), STAND_LOG.name, STAND_META, data_dir)

    assert len(load_catalog(data_dir).motors) == 3                      # inbox is invisible to the selector
    assert staging.list_batches(data_dir)[0]["errors"] == 0

    res = staging.approve_batch(bid, "bench", data_dir)
    cat = load_catalog(data_dir)
    assert res["motors"] == 1 and len(cat.motors) == 4
    assert "bench/sources" in cat.motors.set_index("motor_id").loc["test-bench-bench-7010-kv135", "source"]
    assert staging.list_batches(data_dir) == []

    # re-importing the same setup replaces its points instead of duplicating them
    bid2 = staging.create_batch(r, text.encode(), STAND_LOG.name, STAND_META, data_dir)
    staging.approve_batch(bid2, "bench", data_dir)
    assert len(pd.read_csv(data_dir / "bench" / "test_points.csv")) == 13

    bid3 = staging.create_batch(r, text.encode(), STAND_LOG.name, STAND_META, data_dir)
    staging.reject_batch(bid3, data_dir)
    assert (data_dir / "_rejected" / bid3).is_dir()


def test_approve_blocks_errors_and_id_conflicts(data_dir):
    meta = {"manufacturer": "X", "model": "M1", "prop": "20x6"}
    bad = parse_table(_csv([(50, 2100, 10, 48), (75, 1900, 20, 48), (100, 5800, 35, 48)]), "d.csv", meta)
    bid = staging.create_batch(bad, b"", "d.csv", meta, data_dir)
    with pytest.raises(staging.StagingError, match="error"):
        staging.approve_batch(bid, "own", data_dir)

    ok = parse_table(STAND_LOG.read_text(encoding="utf-8"), STAND_LOG.name, STAND_META)
    staging.approve_batch(staging.create_batch(ok, b"", "a.csv", STAND_META, data_dir), "bench", data_dir)
    again = staging.create_batch(ok, b"", "a.csv", STAND_META, data_dir)
    with pytest.raises(staging.StagingError):
        staging.approve_batch(again, "other_dataset", data_dir)   # same id would live in two datasets


def test_review_edit_renames_motor_everywhere(data_dir):
    r = parse_table(STAND_LOG.read_text(encoding="utf-8"), STAND_LOG.name, STAND_META)
    bid = staging.create_batch(r, b"", "a.csv", STAND_META, data_dir)
    b = staging.load_batch(bid, data_dir)
    b["motors"][0]["motor_id"] = "Bench 7010 v2"
    for p in b["points"]:
        p["motor_id"] = "Bench 7010 v2"
    staging.save_batch(bid, b["motors"], b["points"], data_dir)
    b2 = staging.load_batch(bid, data_dir)
    assert {p["motor_id"] for p in b2["points"]} == {"bench-7010-v2"} == {m["motor_id"] for m in b2["motors"]}
