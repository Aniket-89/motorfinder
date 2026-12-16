import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.battery import (OCV_TABLES, estimate_mass_g, hover_endurance, loaded_voltage,  # noqa: E402
                         ocv_per_cell)


def test_ocv_endpoints():
    soc, v = OCV_TABLES["lipo"]
    assert ocv_per_cell("lipo", 1.0) == v[-1] == 4.20
    assert ocv_per_cell("lipo", 0.0) == v[0] == 3.00
    assert ocv_per_cell("liion", 1.0) == pytest.approx(4.1710)
    assert ocv_per_cell("lipo", 1.5) == 4.20 and ocv_per_cell("lipo", -0.1) == 3.00   # clipped


def test_loaded_voltage_quadratic():
    assert loaded_voltage(25.0, 500.0, 0.05) == pytest.approx(23.9564, abs=1e-3)   # (25 + sqrt(625 - 100)) / 2
    assert loaded_voltage(10.0, 1000.0, 0.1) is None                                # 100 - 400 < 0
    assert loaded_voltage(25.0, 500.0, 0.0) == 25.0


def test_endurance_zero_resistance_equals_energy():
    power, cells, cap = 600.0, 6, 10000
    r = hover_endurance(power, "lipo", cells, cap, 0.8, r_ohm=0.0)
    grid = np.linspace(0.2, 1.0, 4001)
    v = np.interp(grid, *OCV_TABLES["lipo"]) * cells
    energy_wh = cap / 1000 * float(np.sum((v[1:] + v[:-1]) / 2 * np.diff(grid)))
    assert r["end_reason"] == "capacity"
    assert r["flight_time_min"] == pytest.approx(energy_wh / power * 60, rel=0.005)


def test_endurance_step_convergence():
    a = hover_endurance(600.0, "lipo", 6, 10000, 0.8, r_ohm=0.02)
    b = hover_endurance(600.0, "lipo", 6, 10000, 0.8, r_ohm=0.02, step_mah=10000 / 4000)
    assert a["flight_time_min"] == pytest.approx(b["flight_time_min"], rel=0.01)


def test_endurance_cutoff_before_capacity():
    ideal = hover_endurance(1500.0, "lipo", 6, 10000, 0.8, r_ohm=0.0)
    sag = hover_endurance(1500.0, "lipo", 6, 10000, 0.8, r_ohm=0.04)   # hand: cutoff at OCV 23.86 V, ~75% SoC
    assert sag["end_reason"] == "cutoff" and sag["flight_time_min"] < ideal["flight_time_min"]
    assert sag["end_voltage_v"] <= 3.5 * 6 + 0.05
    assert sag["peak_current_a"] > sag["start_current_a"]          # current rises as the pack drains


def test_cannot_deliver():
    r = hover_endurance(50000.0, "lipo", 6, 10000, 0.8, r_ohm=0.05)
    assert r["end_reason"] == "cannot_deliver" and r["flight_time_min"] == 0


def test_default_resistance_used_when_not_given():
    a = hover_endurance(600.0, "lipo", 6, 10000, 0.8)
    b = hover_endurance(600.0, "lipo", 6, 10000, 0.8, r_ohm=6 * 0.03 / 10)
    assert a["flight_time_min"] == b["flight_time_min"]


def test_mass_estimate():
    assert estimate_mass_g("lipo", 6, 10000) == pytest.approx(1480.0)
    assert estimate_mass_g("liion", 6, 10000) == pytest.approx(10 * 6 * 3.6 / 220 * 1000)
