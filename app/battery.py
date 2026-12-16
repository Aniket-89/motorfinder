"""
Battery model: open-circuit voltage, voltage sag and hover endurance at constant power.

Every constant here is an ESTIMATE for a generic pack, not a measurement of yours. Sources and
reasoning are in docs/decisions.md. Give a measured pack resistance and mass when you have them.

Constant power: at a given thrust a motor needs about the same electrical power whatever the bus
voltage, so pack current = power / loaded voltage, and it rises as the pack drains.
Loaded voltage solves V = OCV - (P / V) * R, i.e. V = (OCV + sqrt(OCV^2 - 4 P R)) / 2.
"""
import math
from typing import Literal

import numpy as np

Chemistry = Literal["lipo", "liion"]

# state of charge (0..1) -> open-circuit volts per cell
OCV_TABLES: dict[str, tuple[np.ndarray, np.ndarray]] = {
    # LiPo/LCO, illustrative firmware table: applied-ee.github.io, "Fuel Gauging & SOC" (retrieved 2026-12-16)
    "lipo": (np.array([0, 1, 2, 3, 5, 8, 12, 16, 22, 30, 38, 45, 52, 58, 65, 72, 78, 84, 90, 95, 100]) / 100,
             np.array([3.00, 3.20, 3.30, 3.35, 3.40, 3.45, 3.50, 3.55, 3.60, 3.65, 3.70, 3.75, 3.80, 3.85,
                       3.90, 3.95, 4.00, 4.05, 4.10, 4.15, 4.20])),
    # Li-ion NMC 21700, cell C1202, Table 4 of Energies 2022, 15(23), 9142 (tabular OCV model from OCV tests)
    "liion": (np.array([0, 0.0236, 0.0473, 0.0709, 0.0945, 0.1238, 0.1530, 0.2417, 0.3303, 0.4644, 0.5985,
                        0.7391, 0.8798, 0.9199, 0.9599, 1.0]),
              np.array([2.6929, 3.1683, 3.3177, 3.3668, 3.3923, 3.4225, 3.4561, 3.5478, 3.6094, 3.7059, 3.8368,
                        3.9740, 4.0759, 4.1018, 4.1315, 4.1710])),
}
CUTOFF_V_PER_CELL = {"lipo": 3.5, "liion": 3.0}          # estimated, loaded voltage at which a flight ends
NOMINAL_V_PER_CELL = {"lipo": 3.7, "liion": 3.6}         # estimated
SPECIFIC_ENERGY_WH_PER_KG = {"lipo": 150.0, "liion": 220.0}   # estimated, whole pack
RESISTANCE_OHM_AH = {"lipo": 0.03, "liion": 0.05}         # estimated: cell resistance x capacity (Ah)


def ocv_per_cell(chem: Chemistry, soc: float) -> float:
    soc_pts, volts = OCV_TABLES[chem]
    return float(np.interp(min(max(soc, 0.0), 1.0), soc_pts, volts))


def default_pack_resistance_ohm(chem: Chemistry, cells: int, capacity_mah: float) -> float:
    return cells * RESISTANCE_OHM_AH[chem] / (capacity_mah / 1000)


def estimate_mass_g(chem: Chemistry, cells: int, capacity_mah: float) -> float:
    wh = capacity_mah / 1000 * cells * NOMINAL_V_PER_CELL[chem]
    return wh / SPECIFIC_ENERGY_WH_PER_KG[chem] * 1000


def loaded_voltage(ocv_v: float, power_w: float, r_ohm: float) -> float | None:
    if r_ohm == 0:
        return ocv_v
    disc = ocv_v * ocv_v - 4 * power_w * r_ohm
    if disc < 0:
        return None
    return (ocv_v + math.sqrt(disc)) / 2


def hover_endurance(power_w: float, chem: Chemistry, cells: int, capacity_mah: float, usable_fraction: float,
                    r_ohm: float | None = None, step_mah: float | None = None) -> dict:
    """Hover time at constant power until usable capacity is used or loaded voltage hits the cutoff."""
    r = default_pack_resistance_ohm(chem, cells, capacity_mah) if r_ohm is None else r_ohm
    step = step_mah or capacity_mah / 2000
    cutoff = CUTOFF_V_PER_CELL[chem] * cells
    usable = capacity_mah * usable_fraction

    def state(drawn_mah):
        v = loaded_voltage(ocv_per_cell(chem, 1 - drawn_mah / capacity_mah) * cells, power_w, r)
        return v, (power_w / v if v else None)

    v0, i0 = state(0.0)
    out = {"flight_time_min": 0.0, "end_reason": "cannot_deliver", "start_voltage_v": v0, "end_voltage_v": v0,
           "start_current_a": i0, "peak_current_a": i0, "pack_resistance_ohm": r}
    if v0 is None or v0 <= cutoff:
        if v0 is not None:
            out["end_reason"] = "cutoff"
        return out

    drawn, hours, v, i = 0.0, 0.0, v0, i0
    while drawn < usable:
        d = min(step, usable - drawn)
        v_mid, i_mid = state(drawn + d / 2)           # midpoint of the step
        if v_mid is None:
            out["end_reason"] = "cannot_deliver"
            break
        hours += d / 1000 / i_mid
        drawn += d
        v, i = state(drawn)
        if v is None:
            out["end_reason"] = "cannot_deliver"
            break
        out["peak_current_a"] = max(out["peak_current_a"], i)
        if v <= cutoff:
            out["end_reason"] = "cutoff"
            break
    else:
        out["end_reason"] = "capacity"
    out.update(flight_time_min=hours * 60, end_voltage_v=v)
    return out
