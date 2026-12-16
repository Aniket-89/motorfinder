import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.agent import parse_with_rules  # noqa: E402
from app.data import Setup, load_catalog  # noqa: E402
from app.engine import air_density_ratio, evaluate_setup, isa_temp_c, select  # noqa: E402
from app.schema import Requirements  # noqa: E402
from repair_legacy_csv import repair  # noqa: E402


def make_setup(**motor_overrides) -> Setup:
    """Simple setup: thrust 1000..5000 g across 20..100% throttle."""
    motor = {"motor_id": "m1", "manufacturer": "Test", "model": "TEST KV100", "kv": 100, "mass_g": 200.0,
             "max_current_a": 40.0, "synthetic": True, "source": "test"}
    motor.update(motor_overrides)
    thr = np.array([20, 40, 60, 80, 100], dtype=float)
    thrust = np.array([1000, 2000, 3000, 4000, 5000], dtype=float)
    power = np.array([80, 200, 350, 520, 720], dtype=float)
    return Setup(setup_id="m1|P|12S", motor=motor, prop='P 20x6"', prop_diameter_in=20, prop_pitch_in=6,
                 prop_mass_g=40.0, cells=12,
                 curve={"throttle_pct": thr, "thrust_g": thrust, "power_w": power, "current_a": power / 48,
                        "rpm": thr * 50, "temp_c": np.full(5, 70.0), "voltage_v": np.full(5, 48.0)})


@pytest.fixture(scope="module")
def catalog():
    return load_catalog()


def test_interpolates_exact_test_point():
    r = evaluate_setup(make_setup(), Requirements(mass_kg=12, rotor_count=4), sigma=1.0)   # 3000 g/motor
    assert r["hover_throttle_pct"] == pytest.approx(60)
    assert r["hover_power_w"] == pytest.approx(350)
    assert r["hover_efficiency_gw"] == pytest.approx(3000 / 350, abs=0.01)
    assert r["thrust_to_weight"] == pytest.approx(5000 * 4 / 12000, abs=0.01)


def test_dry_mode_adds_propulsion_mass():
    req = Requirements(mass_kg=10, rotor_count=4, mass_mode="dry", esc_mass_g=60)
    r = evaluate_setup(make_setup(), req, 1.0)
    assert r["auw_kg"] == pytest.approx(10 + 4 * (200 + 40 + 60) / 1000)


def test_altitude_raises_throttle_and_lowers_max_thrust():
    assert air_density_ratio(3000, -4.5) == pytest.approx(0.742, abs=0.003)   # ISA at 3000 m
    sigma = air_density_ratio(3000, 15)   # hot day at altitude: thinner still
    assert sigma < 0.742
    req = Requirements(mass_kg=12, rotor_count=4)
    sea, high = evaluate_setup(make_setup(), req, 1.0), evaluate_setup(make_setup(), req, sigma)
    assert high["hover_throttle_pct"] > sea["hover_throttle_pct"]
    assert high["thrust_to_weight"] == pytest.approx(sea["thrust_to_weight"] * sigma, abs=0.01)  # output rounded


def test_coaxial_needs_more_curve_thrust():
    req = Requirements(mass_kg=12, rotor_count=4)
    plain = evaluate_setup(make_setup(), req, 1.0)
    coax = evaluate_setup(make_setup(), req.model_copy(update={"coaxial": True, "coaxial_loss": 0.2}), 1.0)
    assert coax["hover_power_w"] > plain["hover_power_w"]
    assert coax["hover_efficiency_gw"] < plain["hover_efficiency_gw"]


@pytest.mark.parametrize("update,code", [
    ({"mass_kg": 2}, "below_range"),
    ({"mass_kg": 30}, "above_range"),
    ({"min_thrust_to_weight": 3}, "thrust_to_weight"),
    ({"hover_throttle_max": 50}, "hover_throttle"),
    ({"max_hover_current_a": 5}, "hover_current"),
    ({"max_peak_current_a": 10}, "peak_current"),
    ({"max_prop_diameter_in": 18}, "prop_size"),
    ({"max_motor_mass_g": 150}, "motor_mass"),
    ({"max_temp_c": 60}, "temperature"),
    ({"cells_allowed": [6]}, "cells"),
    ({"min_hover_efficiency_gw": 12}, "efficiency"),
])
def test_each_constraint_rejects_with_reason(update, code):
    req = Requirements(**{"mass_kg": 12, "rotor_count": 4, "min_thrust_to_weight": None, **update})
    r = evaluate_setup(make_setup(), req, 1.0)
    assert not r["passed"]
    assert code in {x["code"] for x in r["reasons"]}


def test_motor_rating_toggle():
    req = Requirements(mass_kg=12, rotor_count=4, min_thrust_to_weight=None)
    weak = make_setup(max_current_a=5.0)
    assert "motor_rating" in {x["code"] for x in evaluate_setup(weak, req, 1.0)["reasons"]}
    assert evaluate_setup(weak, req.model_copy(update={"respect_motor_rating": False}), 1.0)["passed"]


def test_unknown_mass_warns_not_crashes():
    r = evaluate_setup(make_setup(mass_g=float("nan")), Requirements(mass_kg=12, max_motor_mass_g=100), 1.0)
    assert "motor mass unknown" in r["warnings"]
    assert r["motor_mass_g"] is None


def test_flight_time():
    # 12 kg quad -> 3000 g/motor -> 350 W/motor on the test curve -> 1400 W total, 12S 10 Ah LiPo,
    # default pack resistance 12 x 0.03 / 10 = 0.036 ohm, 80 % usable, no avionics
    from app.battery import OCV_TABLES, hover_endurance
    req = Requirements(mass_kg=12, rotor_count=4, battery_capacity_mah=10000, avionics_power_w=0)
    r = evaluate_setup(make_setup(), req, 1.0)
    expected = hover_endurance(1400.0, "lipo", 12, 10000, 0.8, r_ohm=0.036)
    assert r["flight_time_min"] == pytest.approx(expected["flight_time_min"], abs=0.1)
    # sag costs time: below the no-sag energy bound (OCV integrated over 20-100 % charge)
    grid = np.linspace(0.2, 1, 2001)
    v = np.interp(grid, *OCV_TABLES["lipo"]) * 12
    no_sag_min = 10 * float(np.sum((v[1:] + v[:-1]) / 2 * np.diff(grid))) / 1400 * 60
    assert 0.9 * no_sag_min < r["flight_time_min"] < no_sag_min
    assert r["flight_end_reason"] == "cutoff"           # OCV at 20 % is 3.583 V/cell: loaded voltage reaches 42 V first
    assert r["battery_mass_est_kg"] == pytest.approx(10 * 12 * 3.7 / 150, abs=0.01)


def test_liion_chemistry_changes_flight_time():
    base = dict(mass_kg=12, rotor_count=4, battery_capacity_mah=10000, battery_usable_fraction=1.0)   # at 80 % both round to 15.0 min
    lipo = evaluate_setup(make_setup(), Requirements(**base), 1.0)
    liion = evaluate_setup(make_setup(), Requirements(**base, battery_chemistry="liion"), 1.0)
    assert liion["flight_time_min"] != lipo["flight_time_min"]
    assert liion["battery_mass_est_kg"] < lipo["battery_mass_est_kg"]


def test_battery_mass_note_over_take_off_weight():
    from app.engine import battery_mass_notes
    req = Requirements(mass_kg=10, rotor_count=4, battery_capacity_mah=80000)
    r = evaluate_setup(make_setup(), req, 1.0)          # 12S 80 Ah LiPo ~ 23.7 kg estimated
    notes = battery_mass_notes([r], req)
    assert any("heavier than the whole take-off weight" in n for n in notes)
    half = Requirements(mass_kg=10, rotor_count=4, battery_capacity_mah=20000)   # ~5.9 kg
    assert any("over half the take-off weight" in n for n in battery_mass_notes([evaluate_setup(make_setup(), half, 1.0)], half))
    assert battery_mass_notes([evaluate_setup(make_setup(), Requirements(mass_kg=10, rotor_count=4), 1.0)],
                              Requirements(mass_kg=10, rotor_count=4)) == []


def test_catalog_loads_clean(catalog):
    assert len(catalog.setups) >= 30
    assert not [i for i in catalog.issues if i["level"] == "error"]


def test_objectives_order_results(catalog):
    base = dict(mass_kg=10, rotor_count=4)
    by_current = select(catalog, Requirements(**base, objective="min_hover_current"))["results"]
    currents = [r["hover_current_a"] for r in by_current]
    assert currents == sorted(currents)
    by_eff = select(catalog, Requirements(**base, objective="max_hover_efficiency"))["results"]
    effs = [r["hover_efficiency_gw"] for r in by_eff]
    assert effs == sorted(effs, reverse=True)
    fit = select(catalog, Requirements(**base, objective="closest_hover_throttle", hover_throttle_target=50))["results"]
    gaps = [abs(r["hover_throttle_pct"] - 50) for r in fit]
    assert gaps == sorted(gaps)


def test_synthetic_filter(catalog):
    res = select(catalog, Requirements(mass_kg=10, include_synthetic=False, include_rejected=True))
    assert all(not r["synthetic"] for r in res["results"] + res["rejected"])
    assert res["counts"]["excluded_by_filter"] > 0


def test_legacy_repair_undoes_autofill():
    motors, points = repair(ROOT / "legacy" / "motors_data_original.csv")
    assert set(motors["model"]) == {"U11 II KV120", "U13 II KV130", "U13 II KV65"}
    kv65 = points[points.motor_id == "tmotor-u13ii-kv65"]
    assert set(kv65["prop"]) == {"G30*10.5", "G32*11"}
    assert len(points) == len(pd.read_csv(ROOT / "legacy" / "motors_data_original.csv"))


def test_rule_parser_users_example():
    fields, _ = parse_with_rules("efficient motor with all up weight of 10kg for a quadcopter, efficient "
                                 "means low amp, and the 2.5kg per motor be at 50%")
    assert fields["mass_kg"] == 10 and fields["rotor_count"] == 4
    assert fields["hover_throttle_target"] == 50
    assert fields["objective"] == "min_hover_current"


def test_rule_parser_per_motor_only():
    fields, notes = parse_with_rules("hexa, 2kg per motor hovering at 45%, 12S, ESC 40A, frame fits 22 inch props")
    assert fields["mass_kg"] == 12 and fields["rotor_count"] == 6
    assert fields["cells_allowed"] == [12] and fields["max_peak_current_a"] == 40
    assert fields["max_prop_diameter_in"] == 22
    assert any("per motor" in n for n in notes)


def test_unknown_pitch_serialises_as_null():
    """Props known only by diameter (e.g. MF3016) must not break the JSON response."""
    import json
    s = make_setup()
    s.prop_pitch_in = float("nan")
    r = evaluate_setup(s, Requirements(mass_kg=12, rotor_count=4), sigma=1.0)
    assert r["prop_pitch_in"] is None
    json.dumps(r, allow_nan=False)


# --- correctness fixes (2026-12-15 design, step 1) ---

def test_synthetic_hidden_by_default():
    assert Requirements().include_synthetic is False


def test_density_altitude_conversion_matches_isa():
    assert isa_temp_c(2000) == pytest.approx(2.0)
    assert air_density_ratio(2000, isa_temp_c(2000)) == pytest.approx(0.8216, abs=0.001)


def test_hot_air_raises_estimated_motor_temp():
    req = Requirements(mass_kg=12, rotor_count=4, ambient_temp_c=40, bench_ambient_c=25, max_temp_c=80)
    r = evaluate_setup(make_setup(), req, 1.0)          # fixture bench temp_c = 70
    assert r["est_max_temp_c"] == pytest.approx(85)
    assert r["max_temp_c"] == pytest.approx(70)          # bench value kept as measured
    assert any(x["code"] == "temperature" for x in r["reasons"])


def test_cool_air_never_lowers_estimated_temp():
    r = evaluate_setup(make_setup(), Requirements(mass_kg=12, rotor_count=4, ambient_temp_c=0), 1.0)
    assert r["est_max_temp_c"] == pytest.approx(70)


def test_user_prop_mass_fills_gap_only():
    s = make_setup()
    s.prop_mass_g = float("nan")
    req = Requirements(mass_kg=10, rotor_count=4, mass_mode="dry", prop_mass_g=50)
    r = evaluate_setup(s, req, 1.0)
    assert r["auw_kg"] == pytest.approx(10 + 4 * (200 + 50) / 1000)
    assert r["prop_mass_source"] == "user"
    r2 = evaluate_setup(make_setup(), req, 1.0)
    assert r2["prop_mass_source"] == "data"             # fixture has 40 g; user value not applied
    assert r2["auw_kg"] == pytest.approx(10 + 4 * (200 + 40) / 1000)


def test_dry_mode_prop_note_is_single(catalog):
    res = select(catalog, Requirements(mass_kg=10, mass_mode="dry", include_rejected=True))
    assert sum("prop mass" in n for n in res["notes"]) == 1
    assert all("prop mass unknown" not in w for r in res["results"] + res["rejected"] for w in r["warnings"])


def test_altitude_cooling_note(catalog):
    res = select(catalog, Requirements(mass_kg=10, altitude_m=2500))
    assert any("weaker cooling" in n for n in res["notes"])


# --- keyword reader: temperature and density altitude ---

@pytest.mark.parametrize("text,temp", [
    ("quad 8kg at 30 °C", 30), ("hot weather around 35 degrees", 35), ("ambient 40c, hexa", 40),
    ("-10 C winter ops", -10), ("we fly at 3500 m in hot weather around 30 degrees, quad 8kg, 12s", 30),
])
def test_rules_read_temperature(text, temp):
    assert parse_with_rules(text)[0]["ambient_temp_c"] == temp


@pytest.mark.parametrize("text", ["hexa 12s 40a esc", "frame fits 22 inch props", "quad 10 kg"])
def test_rules_no_false_temperature(text):
    assert "ambient_temp_c" not in parse_with_rules(text)[0]


def test_rules_density_altitude():
    out, notes = parse_with_rules("density altitude 2000 m, quad 6 kg")
    assert out["altitude_m"] == 2000 and out["ambient_temp_c"] == pytest.approx(2.0)
    assert any("density altitude" in n for n in notes)


def test_rules_density_altitude_explicit_temp_wins():
    out, _ = parse_with_rules("density altitude 2000 m at 25 °C, quad 6 kg")
    assert out["ambient_temp_c"] == 25


@pytest.mark.parametrize("text", ["need a hexacopter of 18kg, motors must stay below 80 C",
                                  "motor temperature under 90 degrees, quad 8 kg", "max 85 °C motor temp"])
def test_rules_motor_temperature_limit_is_not_air_temperature(text):
    out = parse_with_rules(text)[0]
    assert "ambient_temp_c" not in out
    assert out["max_temp_c"] in (80, 90, 85)


def test_rules_density_altitude_keeps_two_decimals():
    assert parse_with_rules("density altitude 2500 m")[0]["ambient_temp_c"] == pytest.approx(-1.25)


# --- final review: temperature reading ---
@pytest.mark.parametrize("text,ambient,max_temp", [
    ("max take-off weight at 40 C for MN1005", 40, None),
    ("quad 10 kg, ambient 35 C, max motor temperature 100 C", 35, 100),
    ("hover under 60%, 35 C", 35, None),
    ("hexa 18 kg, motors must stay below 80 C, ambient 40 C", 40, 80),
    ("6s 22000mah 25c lipo, quad 3 kg", None, None),
    ("12s 16000mah 50c battery, hexa 12 kg", None, None),
    ("-10 C winter ops", -10, None),
    ("max 85 °C motor temp", None, 85),
])
def test_rules_temperature_goes_to_the_right_field(text, ambient, max_temp):
    out = parse_with_rules(text)[0]
    assert out.get("ambient_temp_c") == ambient
    assert out.get("max_temp_c") == max_temp


def test_operating_point_matches_evaluate_setup():
    from conftest import build_setup
    from app.engine import operating_point
    s = build_setup()
    sigma = air_density_ratio(2000, 15)
    r = evaluate_setup(s, Requirements(mass_kg=10, rotor_count=4), sigma)
    op = operating_point(s, 2500.0, sigma)
    assert op["status"] == "ok"
    assert op["throttle_pct"] == pytest.approx(r["hover_throttle_pct"], abs=0.05)
    assert op["current_a"] == pytest.approx(r["hover_current_a"], abs=0.05)
    assert op["power_w"] == pytest.approx(r["hover_power_w"], abs=0.05)
    assert op["test_voltage_v"] == 48.0


def test_operating_point_out_of_range():
    from conftest import build_setup
    from app.engine import operating_point
    op = operating_point(build_setup(), 500.0, 1.0)
    assert op["status"] == "below_range" and op["throttle_pct"] is None and op["power_w"] is None
    assert operating_point(build_setup(), 6000.0, 1.0)["status"] == "above_range"
