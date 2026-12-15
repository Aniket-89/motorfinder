import pytest

from conftest import build_catalog, build_setup, scaled
from app.analysis import compare, lookup, resolve_setups
from app.schema import Requirements

U11_120 = build_setup("U11 II KV120", "u11-120")
U11_90 = scaled(build_setup("U11-II KV90", "u11-90"), 1.2)
MN801 = scaled(build_setup("MN801S KV120", "mn801-120"), 0.9)
CAT = build_catalog(U11_120, U11_90, MN801)
REQ = Requirements(mass_kg=12, rotor_count=4)      # 3000 g per motor: 60% on the fixture curve


def ids(setups):
    return sorted(s.setup_id for s in setups)


def test_resolver_normalises_punctuation():
    res = resolve_setups(CAT.setups, ["u11 ii"])
    assert ids(res["matched"]) == ids([U11_120, U11_90])
    assert res["unmatched"] == {}


def test_resolver_kv_narrows():
    assert ids(resolve_setups(CAT.setups, ["U11 II KV90"])["matched"]) == [U11_90.setup_id]
    assert ids(resolve_setups(CAT.setups, ["u11-ii kv 90"])["matched"]) == [U11_90.setup_id]


def test_resolver_unmatched_lists_closest():
    res = resolve_setups(CAT.setups, ["U12 II"])
    assert res["matched"] == []
    assert "U11 II KV120" in res["unmatched"]["U12 II"] or "U11-II KV90" in res["unmatched"]["U12 II"]


def test_lookup_shows_failing_setup_with_reasons():
    req = REQ.model_copy(update={"hover_throttle_max": 50})
    table = lookup(CAT, req, ["MN801S"])["table"]
    (row,) = table["rows"]
    assert row["passed"] == "no"
    assert "hover" in row["reasons"]
    assert row["hover_throttle_pct"] == pytest.approx(60, abs=0.1)
    assert {c["key"] for c in table["columns"]} >= {"model", "prop", "cells", "hover_efficiency_gw", "est_max_temp_c"}
    assert next(c for c in table["columns"] if c["key"] == "est_max_temp_c")["estimated"] is True


def test_lookup_applies_altitude():
    row = lookup(CAT, REQ.model_copy(update={"altitude_m": 3000}), ["MN801S"])["table"]["rows"][0]
    assert row["hover_throttle_pct"] == pytest.approx(86.7, abs=0.1)


def test_lookup_ignores_synthetic_filter_but_notes_it():
    syn = build_setup("SYN-X1", "syn-x1", synthetic=True)
    res = lookup(build_catalog(syn), REQ, ["SYN-X1"])
    assert len(res["table"]["rows"]) == 1
    assert any("synthetic" in n for n in res["table"]["notes"])


def test_compare_partial_match_keeps_matched():
    res = compare(CAT, REQ, ["MN801S", "XYZ999"])
    assert len(res["table"]["rows"]) == 1
    assert "XYZ999" in res["unmatched"]


def test_compare_marks_best():
    table = compare(CAT, REQ, ["MN801S", "U11 II KV90"])["table"]
    assert table["best"]["hover_current_a"] == MN801.setup_id
    assert table["best"]["hover_efficiency_gw"] == MN801.setup_id


def test_lookup_needs_a_name():
    with pytest.raises(ValueError):
        lookup(CAT, REQ, [])


@pytest.mark.parametrize("name,model", [
    ("U11 II", "U11II KV120"), ("MN801S", "MN801-S KV150"), ("mn 801s", "MN801-S KV150"),
    ("antigravity 4004", "Antigravity MN4004 KV400"),
])
def test_resolver_matches_real_catalog_spellings(name, model):
    cat = build_catalog(build_setup(model, "x"))
    assert len(resolve_setups(cat.setups, [name])["matched"]) == 1


@pytest.mark.parametrize("name,model", [("KV90", "MN1010 KV900"), ("MN801", "MN8017 KV120"), ("U11", "MU110 KV5")])
def test_resolver_numbers_do_not_run_into_other_numbers(name, model):
    cat = build_catalog(build_setup(model, "x"))
    assert resolve_setups(cat.setups, [name])["matched"] == []


# --- sweep ---
from app.analysis import sweep  # noqa: E402
from app.data import load_catalog  # noqa: E402
from app.engine import select  # noqa: E402
from app.schema import SweepSpec  # noqa: E402

TEST_CAT = build_catalog(build_setup())
ALT_0_3000 = SweepSpec(variable="altitude_m", start=0, stop=3000, step=3000)


def test_sweep_altitude_hand_calc():
    # 12 kg quad -> 3000 g/motor. sigma(3000 m, 15 C) = 0.6919 -> table read at 4336 g, power x sigma
    table = sweep(TEST_CAT, REQ, ALT_0_3000, ["TEST"])["table"]
    row = table["rows"][0]
    assert row["hover_throttle_pct@0"] == pytest.approx(60, abs=0.1)
    assert row["hover_efficiency_gw@0"] == pytest.approx(8.57, abs=0.01)
    assert row["hover_throttle_pct@3000"] == pytest.approx(86.7, abs=0.1)
    assert row["hover_efficiency_gw@3000"] == pytest.approx(7.38, abs=0.02)
    labels = {c["key"]: c["label"] for c in table["columns"]}
    assert labels["hover_efficiency_gw@3000"] == "Hover efficiency (g/W) @ 3000 m"


def test_sweep_out_of_range_cell():
    # 18 kg quad: 4500 g at 0 m is tested (90%); at 3000 m needs 6504 g > 5000 g tested
    row = sweep(TEST_CAT, Requirements(mass_kg=18, rotor_count=4), ALT_0_3000, ["TEST"])["table"]["rows"][0]
    assert row["hover_throttle_pct@0"] == pytest.approx(90, abs=0.1)
    assert row["hover_throttle_pct@3000"] == "out of range"
    assert row["thrust_to_weight@3000"] == pytest.approx(20000 * 0.6919 / 18000, abs=0.01)


def test_sweep_temperature_and_mass_labels():
    t = sweep(TEST_CAT, REQ, SweepSpec(variable="ambient_temp_c", start=0, stop=40, step=20), ["TEST"])["table"]
    assert any(c["label"].endswith("@ 40 °C") for c in t["columns"])
    m = sweep(TEST_CAT, REQ, SweepSpec(variable="mass_kg", start=8, stop=12, step=4,
                                       metrics=["hover_power_w"]), ["TEST"])["table"]
    assert m["rows"][0]["hover_power_w@12"] == pytest.approx(350)
    assert [c["key"] for c in m["columns"]][-2:] == ["hover_power_w@8", "hover_power_w@12"]


def test_sweep_rejects_more_than_25_values():
    with pytest.raises(ValueError):
        sweep(TEST_CAT, REQ, SweepSpec(variable="altitude_m", start=0, stop=5000, step=100), ["TEST"])


def test_sweep_rejects_unknown_metric():
    with pytest.raises(ValueError):
        sweep(TEST_CAT, REQ, SweepSpec(variable="altitude_m", start=0, stop=1000, step=500, metrics=["rpm_x"]), ["TEST"])


def test_sweep_defaults_to_top_shortlist():
    cat = load_catalog()
    req = Requirements(mass_kg=10, rotor_count=4)
    table = sweep(cat, req, SweepSpec(variable="altitude_m", start=0, stop=2000, step=1000), None, top_n=5)["table"]
    top = [r["setup_id"] for r in select(cat, req)["results"][:5]]
    assert [r["setup_id"] for r in table["rows"]] == top


# --- max payload ---
from app.analysis import max_payload  # noqa: E402


def _mp(req):
    return max_payload(TEST_CAT, req, ["TEST"])["table"]["rows"][0]


def test_max_payload_tw_binds():
    row = _mp(Requirements(rotor_count=4))              # min T/W 2.0; max thrust 4 x 5000 g -> 10 kg
    assert row["max_auw_kg"] == pytest.approx(10.0, abs=0.01)
    assert row["limited_by"] == "thrust_to_weight"
    assert row["payload_kg"] is None                    # AUW mode: no dry mass to subtract


def test_max_payload_hover_throttle_binds():
    row = _mp(Requirements(rotor_count=4, min_thrust_to_weight=None, hover_throttle_max=60))   # 3000 g x 4
    assert row["max_auw_kg"] == pytest.approx(12.0, abs=0.01)
    assert row["limited_by"] == "hover_throttle"


def test_max_payload_ignores_min_hover_throttle():
    row = _mp(Requirements(rotor_count=4, hover_throttle_min=50))   # too light is not a payload limit
    assert row["max_auw_kg"] == pytest.approx(10.0, abs=0.01)


def test_max_payload_dry_mode_subtracts_dry_and_propulsion():
    row = _mp(Requirements(rotor_count=4, mass_mode="dry", mass_kg=5))
    # propulsion 4 x (200 + 40) g = 0.96 kg
    assert row["payload_kg"] == pytest.approx(10.0 - 5 - 0.96, abs=0.02)


def test_max_payload_cannot_lift_itself():
    # dry 12 kg at 3000 m: max AUW = 20 kg x 0.6919 / 2 = 6.92 kg < 12 kg + propulsion -> payload clamped to 0
    row = _mp(Requirements(rotor_count=4, mass_mode="dry", mass_kg=12, altitude_m=3000))
    assert row["max_auw_kg"] == pytest.approx(6.92, abs=0.02)
    assert row["payload_kg"] == 0
    assert row["limit_detail"].startswith("cannot lift its own dry mass and propulsion")


def test_max_payload_reports_weight_independent_failures_separately():
    row = _mp(Requirements(rotor_count=4, cells_allowed=[6]))
    assert row["max_auw_kg"] == pytest.approx(10.0, abs=0.01)
    assert "12S not in allowed" in row["other_limits"]


def test_lookup_marks_out_of_range_like_sweep():
    row = lookup(TEST_CAT, Requirements(mass_kg=2, rotor_count=4), ["TEST"])["table"]["rows"][0]   # 500 g < 1000 g tested
    assert row["hover_throttle_pct"] == "out of range"
    assert row["thrust_to_weight"] == pytest.approx(10.0)
    assert "below lowest tested point" in row["reasons"]


def test_sweep_title_leaves_out_the_swept_input():
    title = sweep(TEST_CAT, REQ, ALT_0_3000, ["TEST"])["table"]["title"]
    assert title.startswith("Altitude 0 to 3000 m") and " 0 m," not in title and "15 °C" in title
    title = sweep(TEST_CAT, REQ, SweepSpec(variable="mass_kg", start=8, stop=12, step=4), ["TEST"])["table"]["title"]
    assert title.startswith("Weight 8 to 12 kg") and "12 kg," not in title


# --- final review fixes ---

def _no_prop_mass(setup):
    setup.prop_mass_g = float("nan")
    return setup


def test_dry_payload_flags_missing_prop_mass():
    cat = build_catalog(_no_prop_mass(build_setup()))
    out = max_payload(cat, Requirements(rotor_count=4, mass_mode="dry", mass_kg=5), ["TEST"])
    row = out["table"]["rows"][0]
    assert "prop mass" in row["missing_mass"]
    assert row["payload_kg"] == pytest.approx(10.0 - 5 - 0.8, abs=0.02)      # motors counted, props not
    assert any("overstated" in n for n in out["table"]["notes"])


def test_dry_payload_unknown_when_motor_mass_missing():
    cat = build_catalog(build_setup(mass_g=float("nan")))
    row = max_payload(cat, Requirements(rotor_count=4, mass_mode="dry", mass_kg=5), ["TEST"])["table"]["rows"][0]
    assert row["payload_kg"] is None and "motor mass" in row["missing_mass"]


def test_user_prop_mass_clears_the_flag():
    cat = build_catalog(_no_prop_mass(build_setup()))
    out = max_payload(cat, Requirements(rotor_count=4, mass_mode="dry", mass_kg=5, prop_mass_g=40), ["TEST"])
    assert out["table"]["rows"][0]["missing_mass"] == ""
    assert not any("overstated" in n for n in out["table"]["notes"])


def test_dry_lookup_and_sweep_note_missing_mass():
    cat = build_catalog(_no_prop_mass(build_setup()))
    req = Requirements(rotor_count=4, mass_mode="dry", mass_kg=8)
    assert any("prop mass" in n for n in lookup(cat, req, ["TEST"])["table"]["notes"])
    assert any("prop mass" in n for n in sweep(cat, req, ALT_0_3000, ["TEST"])["table"]["notes"])


@pytest.mark.parametrize("spec", [
    SweepSpec(variable="mass_kg", start=0, stop=20, step=5),
    SweepSpec(variable="altitude_m", start=0, stop=50000, step=10000),
    SweepSpec(variable="ambient_temp_c", start=40, stop=80, step=20),
])
def test_sweep_values_outside_allowed_inputs_are_rejected(spec):
    with pytest.raises(ValueError, match="outside"):
        sweep(TEST_CAT, REQ, spec, ["TEST"])



def test_compare_best_only_counts_setups_that_meet_limits():
    big = build_setup("BIG KV50", "big", prop='P 30x10"')
    big.curve = dict(big.curve, thrust_g=big.curve["thrust_g"] * 4)          # lowest tested 4000 g > 3000 g hover
    cat = build_catalog(big, MN801)
    table = compare(cat, REQ.model_copy(update={"min_thrust_to_weight": None}), ["BIG", "MN801S"])["table"]
    assert table["best"].get("thrust_to_weight") != big.setup_id          # BIG has higher T/W but fails


def test_compare_best_falls_back_to_all_rows_when_none_pass():
    table = compare(CAT, REQ.model_copy(update={"cells_allowed": [6]}), ["MN801S", "U11 II KV90"])["table"]
    assert table["best"]["hover_current_a"] == MN801.setup_id
