"""
Deterministic propulsion selection engine.

For every tested setup (motor + prop + cells) it:
  1. works out the thrust each motor must make at hover (incl. own mass, coax loss, air density),
  2. interpolates the setup's measured curve at that thrust -> throttle, current, power, rpm,
  3. checks every enabled constraint and records a reason for each failure,
  4. ranks the survivors by the chosen objective.

Air density: at the same rpm thrust and power both scale with rho. So hover thrust T at
density ratio sigma corresponds to the sea-level table point T/sigma, with power x sigma.
"""
import math
from collections import Counter

import numpy as np

from . import battery
from .data import Catalog, Setup
from .schema import Requirements



def air_density_ratio(altitude_m: float, temp_c: float) -> float:
    """sigma = rho / rho_sea_level_ISA, from ISA pressure at altitude and the actual temperature."""
    pressure = 101325.0 * (1 - 2.25577e-5 * altitude_m) ** 5.25588
    rho = pressure / (287.05 * (temp_c + 273.15))
    return rho / 1.225


def isa_temp_c(altitude_m: float) -> float:
    """ISA standard temperature at an altitude: used to turn a density altitude into (elevation, temperature)."""
    return 15.0 - 6.5 * altitude_m / 1000


def _nan_to_none(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def operating_point(s: Setup, thrust_g: float, sigma: float) -> dict:
    """One motor's operating point at a thrust, from the measured sea-level curve (never extrapolated).

    Density: thrust T at density ratio sigma is the sea-level point T/sigma, with current and power x sigma.
    Outside the tested range the numbers are None and status says which side.
    """
    c = s.curve
    T = c["thrust_g"]
    curve_thrust_g = thrust_g / sigma
    out = {"status": "ok", "curve_thrust_g": curve_thrust_g, "throttle_pct": None, "current_a": None,
           "power_w": None, "rpm": None, "test_voltage_v": float(np.nanmedian(c["voltage_v"]))}
    if curve_thrust_g < T[0]:
        out["status"] = "below_range"
    elif curve_thrust_g > T[-1]:
        out["status"] = "above_range"
    else:
        out.update(throttle_pct=float(np.interp(curve_thrust_g, T, c["throttle_pct"])),
                   current_a=sigma * float(np.interp(curve_thrust_g, T, c["current_a"])),
                   power_w=sigma * float(np.interp(curve_thrust_g, T, c["power_w"])),
                   rpm=float(np.interp(curve_thrust_g, T, c["rpm"])))
    return out


def evaluate_setup(s: Setup, req: Requirements, sigma: float) -> dict:
    reasons: list[dict] = []
    warnings: list[str] = []
    n = req.rotor_count
    m = s.motor

    def reject(code, msg):
        reasons.append({"code": code, "message": msg})

    # --- mass & required thrust ---
    motor_mass = float(m["mass_g"]) if _nan_to_none(m.get("mass_g")) is not None else float("nan")
    if math.isnan(motor_mass):
        warnings.append("motor mass unknown")
    if not math.isnan(s.prop_mass_g):
        prop_mass, prop_mass_source = s.prop_mass_g, "data"
    elif req.prop_mass_g is not None:
        prop_mass, prop_mass_source = req.prop_mass_g, "user"
    else:
        prop_mass, prop_mass_source = float("nan"), "unknown"
    per_rotor_g = np.nansum([motor_mass, prop_mass]) + req.esc_mass_g
    propulsion_mass_g = per_rotor_g * n

    auw_g = req.mass_kg * 1000 + (propulsion_mass_g if req.mass_mode == "dry" else 0.0)
    hover_thrust_g = auw_g / n
    coax_factor = (1 - req.coaxial_loss) if req.coaxial else 1.0
    curve_thrust_g = hover_thrust_g / coax_factor / sigma   # point to read from the isolated sea-level table

    c = s.curve
    T = c["thrust_g"]
    op = operating_point(s, hover_thrust_g / coax_factor, sigma)
    hover = {"throttle_pct": None, "current_a": None, "power_w": None, "rpm": None, "efficiency_gw": None}
    if op["status"] == "below_range":
        reject("below_range", f"hover needs {curve_thrust_g:.0f} g/motor, below lowest tested point "
                              f"{T[0]:.0f} g @ {c['throttle_pct'][0]:.0f}% (motor oversized)")
    elif op["status"] == "above_range":
        reject("above_range", f"hover needs {curve_thrust_g:.0f} g/motor, above max tested {T[-1]:.0f} g "
                              f"(motor too small)")
    else:
        hover = {k: op[k] for k in ("throttle_pct", "current_a", "power_w", "rpm")}
        hover["efficiency_gw"] = hover_thrust_g / op["power_w"]

    # --- full-throttle envelope ---
    max_thrust_total_g = T[-1] * sigma * coax_factor * n
    thrust_to_weight = max_thrust_total_g / auw_g
    # ESC sizing stays at the sea-level value even at altitude (worst case if flown lower/colder)
    peak_current = float(c["current_a"][-1]) * max(sigma, 1.0)
    top_throttle = float(c["throttle_pct"].max())
    if top_throttle < 100:
        warnings.append(f"curve tops out at {top_throttle:.0f}% throttle: max thrust & peak current are underestimated")
    max_temp = float(np.nanmax(c["temp_c"])) if not np.all(np.isnan(c["temp_c"])) else float("nan")
    # estimate: hotter air than on the bench adds the difference; cooler air is not credited (conservative)
    est_max_temp = float("nan") if math.isnan(max_temp) else max_temp + max(0.0, req.ambient_temp_c - req.bench_ambient_c)
    voltage = float(np.nanmedian(c["voltage_v"]))

    # --- constraints (None = switched off) ---
    h_thr = hover["throttle_pct"]
    if h_thr is not None:
        if req.hover_throttle_min is not None and h_thr < req.hover_throttle_min:
            reject("hover_throttle", f"hovers at {h_thr:.1f}% < min {req.hover_throttle_min:g}%")
        if req.hover_throttle_max is not None and h_thr > req.hover_throttle_max:
            reject("hover_throttle", f"hovers at {h_thr:.1f}% > max {req.hover_throttle_max:g}%")
    if req.min_thrust_to_weight is not None and thrust_to_weight < req.min_thrust_to_weight:
        reject("thrust_to_weight", f"T/W {thrust_to_weight:.2f} < required {req.min_thrust_to_weight:g}")
    if req.cells_allowed and s.cells not in req.cells_allowed:
        reject("cells", f"{s.cells}S not in allowed {req.cells_allowed}")
    if hover["current_a"] is not None:
        if req.max_hover_current_a is not None and hover["current_a"] > req.max_hover_current_a:
            reject("hover_current", f"hover current {hover['current_a']:.1f} A > max {req.max_hover_current_a:g} A")
        total_hover_a = hover["current_a"] * n
        if req.max_total_hover_current_a is not None and total_hover_a > req.max_total_hover_current_a:
            reject("total_current", f"total hover current {total_hover_a:.0f} A > max {req.max_total_hover_current_a:g} A")
        if req.min_hover_efficiency_gw is not None and hover["efficiency_gw"] < req.min_hover_efficiency_gw:
            reject("efficiency", f"hover {hover['efficiency_gw']:.2f} g/W < min {req.min_hover_efficiency_gw:g} g/W")
    if req.max_peak_current_a is not None and peak_current > req.max_peak_current_a:
        reject("peak_current", f"full-throttle {peak_current:.1f} A > ESC limit {req.max_peak_current_a:g} A")
    rated = _nan_to_none(m.get("max_current_a"))
    if req.respect_motor_rating and rated is not None and peak_current > float(rated):
        reject("motor_rating", f"full-throttle {peak_current:.1f} A exceeds motor rating {float(rated):g} A")
    if req.min_prop_diameter_in is not None and s.prop_diameter_in < req.min_prop_diameter_in:
        reject("prop_size", f'prop {s.prop_diameter_in:g}" < min {req.min_prop_diameter_in:g}"')
    if req.max_prop_diameter_in is not None and s.prop_diameter_in > req.max_prop_diameter_in:
        reject("prop_size", f'prop {s.prop_diameter_in:g}" > frame max {req.max_prop_diameter_in:g}"')
    if req.max_motor_mass_g is not None:
        if math.isnan(motor_mass):
            warnings.append("max motor mass not checked (mass unknown)")
        elif motor_mass > req.max_motor_mass_g:
            reject("motor_mass", f"motor {motor_mass:.0f} g > max {req.max_motor_mass_g:g} g")
    if req.max_temp_c is not None and not math.isnan(est_max_temp) and est_max_temp > req.max_temp_c:
        hot = "" if est_max_temp == max_temp else f" (bench {max_temp:.0f} °C + hotter air, estimated)"
        reject("temperature", f"runs {est_max_temp:.0f} °C{hot} > max {req.max_temp_c:g} °C")

    # --- endurance (constant power, voltage sag; battery constants are estimates, see app/battery.py) ---
    flight_time = flight_end = battery_mass_kg = None
    total_hover_power = hover["power_w"] * n if hover["power_w"] is not None else None
    battery_wh = None
    if req.battery_capacity_mah:
        chem = req.battery_chemistry
        battery_wh = req.battery_capacity_mah / 1000 * s.cells * battery.NOMINAL_V_PER_CELL[chem]
        battery_mass_kg = battery.estimate_mass_g(chem, s.cells, req.battery_capacity_mah) / 1000
        if total_hover_power is not None:
            e = battery.hover_endurance(total_hover_power + req.avionics_power_w, chem, s.cells,
                                        req.battery_capacity_mah, req.battery_usable_fraction)
            flight_time, flight_end = e["flight_time_min"], e["end_reason"]

    return {
        "setup_id": s.setup_id,
        "motor_id": m["motor_id"],
        "manufacturer": m["manufacturer"],
        "model": m["model"],
        "kv": _nan_to_none(m.get("kv")),
        "synthetic": bool(m["synthetic"]),
        "source": m["source"],
        "prop": s.prop,
        "prop_diameter_in": _nan_to_none(s.prop_diameter_in),
        "prop_pitch_in": _nan_to_none(s.prop_pitch_in),
        "cells": s.cells,
        "voltage_v": round(voltage, 2),
        "motor_mass_g": _nan_to_none(motor_mass),
        "propulsion_mass_g": round(propulsion_mass_g, 1),
        "auw_kg": round(auw_g / 1000, 3),
        "hover_thrust_g": round(hover_thrust_g, 1),
        "hover_throttle_pct": _round(hover["throttle_pct"], 1),
        "hover_current_a": _round(hover["current_a"], 2),
        "hover_power_w": _round(hover["power_w"], 1),
        "hover_rpm": _round(hover["rpm"], 0),
        "hover_efficiency_gw": _round(hover["efficiency_gw"], 2),
        "total_hover_current_a": _round(hover["current_a"] * n if hover["current_a"] is not None else None, 1),
        "total_hover_power_w": _round(total_hover_power, 0),
        "max_thrust_total_g": round(max_thrust_total_g),
        "thrust_to_weight": round(thrust_to_weight, 2),
        "peak_current_a": round(peak_current, 1),
        "max_temp_c": _nan_to_none(max_temp),
        "est_max_temp_c": _nan_to_none(est_max_temp),
        "prop_mass_source": prop_mass_source,
        "tested_throttle_min": float(c["throttle_pct"].min()),
        "tested_throttle_max": top_throttle,
        "battery_wh": _round(battery_wh, 0),
        "flight_time_min": _round(flight_time, 1),
        "flight_end_reason": flight_end,
        "battery_mass_est_kg": _round(battery_mass_kg, 2),
        "passed": not reasons,
        "reasons": reasons,
        "warnings": warnings,
    }


def _round(x, nd):
    return None if x is None else round(x, nd)


# (result key, higher_is_better)
SINGLE_OBJECTIVES = {
    "min_hover_current": ("hover_current_a", False),
    "max_hover_efficiency": ("hover_efficiency_gw", True),
    "min_hover_power": ("total_hover_power_w", False),
    "max_flight_time": ("flight_time_min", True),
    "min_propulsion_mass": ("propulsion_mass_g", False),
    "max_thrust_to_weight": ("thrust_to_weight", True),
}


def _normalize(values, higher_is_better: bool) -> np.ndarray:
    """Min-max to 0..1 where 1 is best; unknown values get a neutral 0.5."""
    v = np.array([np.nan if x is None else x for x in values], dtype=float)
    known = ~np.isnan(v)
    out = np.full(len(v), 0.5)
    if known.sum() == 0:
        return out
    lo, hi = np.nanmin(v), np.nanmax(v)
    if hi - lo < 1e-12:
        out[known] = 1.0
    else:
        out[known] = (v[known] - lo) / (hi - lo)
        if not higher_is_better:
            out[known] = 1 - out[known]
    return out


def score_candidates(cands: list[dict], req: Requirements) -> None:
    """Attach 'score' (0..1, higher is better) and 'score_breakdown' to each passing candidate."""
    if not cands:
        return
    target = req.hover_throttle_target

    if req.objective == "closest_hover_throttle":
        for c in cands:
            c["score"] = -abs(c["hover_throttle_pct"] - target)
        return
    if req.objective in SINGLE_OBJECTIVES:
        key, higher = SINGLE_OBJECTIVES[req.objective]
        for c in cands:
            v = c[key]
            c["score"] = (-math.inf if v is None else (v if higher else -v))
        return

    # weighted: each metric normalized across the passing set, then weighted average
    w = req.weights
    tw_cap = 1.5 * (req.min_thrust_to_weight or 2.0)   # beyond this, extra T/W earns nothing
    metrics = {
        "efficiency": (w.efficiency, _normalize([c["hover_efficiency_gw"] for c in cands], True)),
        "current": (w.current, _normalize([c["hover_current_a"] for c in cands], False)),
        "throttle_fit": (w.throttle_fit, _normalize([abs(c["hover_throttle_pct"] - target) for c in cands], False)),
        "thrust_to_weight": (w.thrust_to_weight, _normalize([min(c["thrust_to_weight"], tw_cap) for c in cands], True)),
        # unknown motor mass would make propulsion mass look artificially low, so treat it as unknown
        "mass": (w.mass, _normalize([c["propulsion_mass_g"] if c["motor_mass_g"] is not None else None
                                     for c in cands], False)),
        "temperature": (w.temperature, _normalize([c["est_max_temp_c"] for c in cands], False)),
    }
    total_w = sum(weight for weight, _ in metrics.values()) or 1.0
    for i, c in enumerate(cands):
        breakdown = {k: round(float(norm[i]), 3) for k, (weight, norm) in metrics.items() if weight > 0}
        c["score"] = round(sum(weight * norm[i] for weight, norm in metrics.values()) / total_w, 4)
        c["score_breakdown"] = breakdown


def explain(best: dict, req: Requirements) -> str:
    """Plain-language summary built from numbers only (no LLM, nothing invented)."""
    parts = [
        f"{best['model']} with {best['prop']} on {best['cells']}S hovers at "
        f"{best['hover_throttle_pct']:.0f}% throttle (target {req.hover_throttle_target:g}%), drawing "
        f"{best['hover_current_a']:.1f} A per motor / {best['total_hover_current_a']:.0f} A total "
        f"at {best['hover_efficiency_gw']:.2f} g/W.",
        f"Max thrust {best['max_thrust_total_g'] / 1000:.1f} kg gives T/W {best['thrust_to_weight']:.2f}; "
        f"peak current {best['peak_current_a']:.0f} A per motor.",
    ]
    if best["flight_time_min"] is not None:
        parts.append(f"Estimated hover time {best['flight_time_min']:.0f} min.")
    if best["synthetic"]:
        parts.append("NOTE: synthetic test motor, not a real product.")
    return " ".join(parts)


def battery_mass_notes(results: list[dict], req: Requirements) -> list[str]:
    """Flag an estimated battery mass that is implausible for the take-off weight (worst shown setup)."""
    shares = [(r["battery_mass_est_kg"], r["auw_kg"]) for r in results
              if r.get("battery_mass_est_kg") is not None and r.get("auw_kg")]
    if not shares:
        return []
    mass, auw = max(shares, key=lambda x: x[0] / x[1])
    if mass > auw:
        return [f"estimated battery mass {mass:.1f} kg is heavier than the whole take-off weight ({auw:g} kg): "
                f"check the capacity (battery mass estimated from {req.battery_chemistry} energy density)"]
    if mass > auw / 2:
        return [f"estimated battery mass {mass:.1f} kg is over half the take-off weight ({auw:g} kg) "
                f"(estimated from {req.battery_chemistry} energy density)"]
    return []


def filter_setups(catalog: Catalog, req: Requirements) -> tuple[list[Setup], int]:
    """Catalog setups after the synthetic and manufacturer filters, plus how many were excluded."""
    setups = catalog.setups
    excluded = 0
    if not req.include_synthetic:
        before = len(setups)
        setups = [s for s in setups if not s.motor["synthetic"]]
        excluded += before - len(setups)
    if req.manufacturers:
        wanted = {x.lower() for x in req.manufacturers}
        before = len(setups)
        setups = [s for s in setups if str(s.motor["manufacturer"]).lower() in wanted]
        excluded += before - len(setups)
    return setups, excluded


def select(catalog: Catalog, req: Requirements) -> dict:
    sigma = air_density_ratio(req.altitude_m, req.ambient_temp_c)
    setups, excluded = filter_setups(catalog, req)

    evaluated = [evaluate_setup(s, req, sigma) for s in setups]
    passed = [e for e in evaluated if e["passed"]]
    rejected = [e for e in evaluated if not e["passed"]]

    score_candidates(passed, req)
    passed.sort(key=lambda c: (c["score"], c["hover_efficiency_gw"] or 0), reverse=True)
    for rank, c in enumerate(passed, 1):
        c["rank"] = rank

    notes = []
    if req.objective == "max_flight_time" and not req.battery_capacity_mah:
        notes.append("objective max_flight_time needs battery_capacity_mah; all flight times are empty")
    current_objective = req.objective == "min_hover_current" or (req.objective == "weighted" and req.weights.current > 0)
    if current_objective and len({c["cells"] for c in passed}) > 1:
        notes.append("results mix cell counts: higher-voltage setups draw fewer amps for the same power, "
                     "so compare hover power (W) for energy and amps for ESC/wiring sizing")
    if req.mass_mode == "dry":
        unknown = sum(e["prop_mass_source"] == "unknown" for e in evaluated)
        if unknown:
            notes.append(f"prop mass unknown for {unknown} setups: take-off weight is undercounted; "
                         f"set prop_mass_g if you know it")
    if req.altitude_m > 1500:
        notes.append("estimated motor temperature ignores weaker cooling in thin air")
    if abs(sigma - 1) > 0.02:
        notes.append(f"air density {sigma:.3f}× sea level applied to thrust and power")
    notes += battery_mass_notes(passed[: req.top_n], req)

    return {
        "air_density_ratio": round(sigma, 4),
        "counts": {"evaluated": len(evaluated), "passed": len(passed),
                   "rejected": len(rejected), "excluded_by_filter": excluded},
        "rejection_summary": dict(Counter(r["code"] for e in rejected for r in e["reasons"]).most_common()),
        "summary": explain(passed[0], req) if passed else "No setup meets all constraints. "
                   "Check the rejection summary to see which constraint to relax.",
        "results": passed[: req.top_n],
        "rejected": rejected if req.include_rejected else [],
        "notes": notes,
    }
