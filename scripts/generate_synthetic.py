"""
Generate SYNTHETIC motor test data for exercising the selection engine.

These are NOT real products. Every motor is named "SYN-..." and flagged
synthetic=True so it can be filtered out once real datasheets are loaded.
The numbers come from a simple physics model, so curves have realistic shapes
(g/W falls with throttle, current rises ~throttle^3, etc.):

  prop:   T = Ct * rho * n^2 * D^4        P_shaft = Cp * rho * n^3 * D^5     (n in rev/s)
  motor:  rpm = KV * (V_eff - I*R)        I = I0 + Q / Kt,  Kt = 60 / (2*pi*KV)
  ESC:    V_eff = throttle * V_batt       I_batt = V_eff * I / (V_batt * eta_esc)

Ct/Cp are calibrated so a replica of the T-Motor U11 II KV120 + 26x8.5 lands
within ~10% of its real datasheet table (run with --calibrate to check).

Usage:  python scripts/generate_synthetic.py [--calibrate]
"""
import math
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "synthetic"

RHO = 1.225
ETA_ESC = 0.95
V_PER_CELL = 3.95          # loaded pack voltage used for bench tests
AMBIENT_C = 25.0
THROTTLES = [30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90, 100]
SOURCE = "SYNTHETIC physics model (scripts/generate_synthetic.py) - test only"

# model, kv, cells, mass_g, R_ohm, I0_A (no-load), max_current_a, props[(dia_in, pitch_in, prop_mass_g)]
MOTORS = [
    ("SYN-2207 KV1950", 1950, 6, 32, 0.060, 1.20, 45, [(5.1, 4.5, 4)]),
    ("SYN-2810 KV1100", 1100, 6, 70, 0.055, 1.00, 45, [(7.0, 4.0, 8), (8.0, 4.5, 10)]),
    ("SYN-3115 KV900", 900, 6, 120, 0.045, 1.00, 65, [(9.0, 4.5, 14), (10.0, 5.0, 17)]),
    ("SYN-4006 KV380", 380, 6, 72, 0.180, 0.40, 26, [(13.0, 4.4, 15), (15.0, 5.0, 20)]),
    ("SYN-4114 KV400", 400, 6, 150, 0.110, 0.60, 42, [(15.0, 5.5, 22), (16.0, 5.4, 25)]),
    ("SYN-5008 KV340", 340, 6, 155, 0.110, 0.60, 45, [(16.0, 5.4, 25), (18.0, 6.1, 32)]),
    ("SYN-5010 KV280", 280, 6, 190, 0.100, 0.60, 35, [(18.0, 6.1, 32)]),
    ("SYN-5008 KV170", 170, 12, 160, 0.420, 0.30, 32, [(18.0, 6.1, 32), (20.0, 6.5, 40)]),
    ("SYN-6007 KV160", 160, 12, 230, 0.260, 0.40, 45, [(20.0, 6.5, 40), (22.0, 6.6, 48)]),
    ("SYN-7010 KV135", 135, 12, 300, 0.200, 0.50, 45, [(22.0, 6.6, 48), (24.0, 7.2, 56)]),
    ("SYN-7010 KV270", 270, 6, 300, 0.055, 1.00, 65, [(22.0, 6.6, 48), (24.0, 7.2, 56)]),
    ("SYN-8318 KV100", 100, 12, 590, 0.140, 0.60, 50, [(26.0, 8.5, 75), (28.0, 9.2, 90)]),
    ("SYN-10016 KV90", 90, 12, 720, 0.110, 0.70, 55, [(28.0, 9.2, 90), (30.0, 10.5, 110)]),
    ("SYN-10016 KV45", 45, 24, 720, 0.440, 0.35, 35, [(30.0, 10.5, 110), (32.0, 11.0, 130)]),
]


def prop_coeffs(dia_in: float, pitch_in: float) -> tuple[float, float]:
    """Static thrust/power coefficients; both grow with pitch/diameter ratio."""
    pd_ratio = pitch_in / dia_in
    return 0.056 + 0.056 * pd_ratio, 0.012 + 0.036 * pd_ratio


def operating_point(kv, R, I0, v_batt, throttle, dia_in, pitch_in):
    """Solve motor+prop equilibrium speed by bisection on n (rev/s)."""
    D = dia_in * 0.0254
    ct, cp = prop_coeffs(dia_in, pitch_in)
    kt = 60.0 / (2 * math.pi * kv)
    v_eff = throttle * v_batt

    def residual(n):
        torque = cp * RHO * n**2 * D**5 / (2 * math.pi)
        i_motor = I0 + torque / kt
        return kv * (v_eff - i_motor * R) / 60.0 - n   # >0 means motor could spin faster

    lo, hi = 0.0, kv * v_eff / 60.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if residual(mid) > 0 else (lo, mid)
    n = (lo + hi) / 2

    torque = cp * RHO * n**2 * D**5 / (2 * math.pi)
    i_motor = I0 + torque / kt
    i_batt = v_eff * i_motor / (v_batt * ETA_ESC)
    thrust_g = ct * RHO * n**2 * D**4 / 9.80665 * 1000
    loss_w = i_motor**2 * R + I0 * v_eff
    return {
        "thrust_g": round(thrust_g),
        "current_a": round(i_batt, 2),
        "power_w": round(i_batt * v_batt),
        "rpm": round(n * 60),
        "torque_nm": round(torque, 3),
        "loss_w": loss_w,
    }


def motor_id(model: str) -> str:
    return "syn-" + model.lower().replace("syn-", "").replace(" ", "-")


def generate() -> tuple[pd.DataFrame, pd.DataFrame]:
    motors, points = [], []
    for model, kv, cells, mass, R, I0, i_max, props in MOTORS:
        mid = motor_id(model)
        v_batt = round(cells * V_PER_CELL, 1)
        peak_power = 0.0
        for dia, pitch, prop_mass in props:
            sweep = [operating_point(kv, R, I0, v_batt, t / 100, dia, pitch) for t in THROTTLES]
            # One temperature per setup, like datasheet tables: reached at full throttle.
            # Rough model: rise proportional to the share of input power lost as heat.
            loss_fraction = sweep[-1]["loss_w"] / sweep[-1]["power_w"]
            temp = round(AMBIENT_C + 250 * loss_fraction)
            for t, op in zip(THROTTLES, sweep):
                peak_power = max(peak_power, op["power_w"])
                points.append({
                    "motor_id": mid, "prop": f'SYN {dia:g}x{pitch:g}" CF',
                    "prop_diameter_in": dia, "prop_pitch_in": pitch, "prop_mass_g": prop_mass,
                    "cells": cells, "voltage_v": v_batt, "throttle_pct": t,
                    "thrust_g": op["thrust_g"], "current_a": op["current_a"], "power_w": op["power_w"],
                    "rpm": op["rpm"], "torque_nm": op["torque_nm"], "temp_c": temp,
                })
        motors.append({
            "motor_id": mid, "manufacturer": "Synthetic", "model": model, "kv": kv, "mass_g": mass,
            "cells_min": cells, "cells_max": cells, "max_current_a": i_max,
            "max_power_w": round(i_max * cells * V_PER_CELL), "price_usd": round(20 + mass * 0.45),
            "synthetic": True, "source": SOURCE, "notes": "test data, not a real product",
        })
    return pd.DataFrame(motors), pd.DataFrame(points)


def calibrate():
    """Compare a modeled U11 II KV120 replica against the real repaired T-Motor table."""
    real_path = ROOT / "legacy" / "tmotor_legacy" / "test_points.csv"
    real = pd.read_csv(real_path)
    real = real[(real.motor_id == "tmotor-u11ii-kv120") & (real.prop_diameter_in == 26)]
    print(f"{'thr':>4} | {'thrust real/model':>18} | {'amps real/model':>16} | {'g/W real/model':>15}")
    for _, r in real.iloc[::3].iterrows():
        op = operating_point(120, 0.085, 0.5, 48.0, r.throttle_pct / 100, 26, 8.5)
        print(f"{r.throttle_pct:4.0f} | {r.thrust_g:8.0f} / {op['thrust_g']:<7} | "
              f"{r.current_a:6.2f} / {op['current_a']:<7} | "
              f"{r.thrust_g / r.power_w:5.2f} / {op['thrust_g'] / op['power_w']:.2f}")


if __name__ == "__main__":
    if "--calibrate" in sys.argv:
        calibrate()
        sys.exit()
    motors, points = generate()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    motors.to_csv(OUT_DIR / "motors.csv", index=False)
    points.to_csv(OUT_DIR / "test_points.csv", index=False)
    print(f"Wrote {len(motors)} synthetic motors, {len(points)} test points to {OUT_DIR}")
