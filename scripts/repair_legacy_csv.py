"""
Repair the legacy T-Motor CSV into the normalized two-table schema.

The legacy file was damaged by spreadsheet autofill: within each test sweep the
KV number (and for U13 II the propeller pitch) was incremented row by row, so one
motor tested at 40..100% throttle looked like 20 different motors.

Repair rule: a new sweep starts whenever throttle does not increase or the base
model changes. The FIRST row of each sweep holds the real KV and propeller, and
every other row of that sweep inherits them.

Usage:  python scripts/repair_legacy_csv.py [legacy_csv] [out_dir]
"""
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_IN = ROOT / "legacy" / "motors_data_original.csv"
DEFAULT_OUT = ROOT / "legacy" / "tmotor_legacy"

SOURCE = "T-Motor datasheet tables (legacy CSV, repaired autofill damage)"


def parse_prop(prop: str) -> tuple[float, float]:
    """'T-MOTOR 26*8.5" CF' -> (26.0, 8.5); 'G32*11' -> (32.0, 11.0)"""
    m = re.search(r"(\d+(?:\.\d+)?)\s*\*\s*(\d+(?:\.\d+)?)", prop)
    if not m:
        raise ValueError(f"Cannot parse propeller size from {prop!r}")
    return float(m.group(1)), float(m.group(2))


def clean_prop_name(prop: str) -> str:
    return re.sub(r"\s+", " ", prop.replace('"', '" ').replace("  ", " ")).strip()


def repair(legacy_csv: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_csv(legacy_csv)
    # "U11-Ⅱ", "U13Ⅱ" and "U13 II" are all spellings of the same family name
    df["type_norm"] = (df["Type"].str.replace("Ⅱ", "II")
                       .str.replace(r"(\d)\s*-?\s*II\b", r"\1 II", regex=True)
                       .str.replace(r"\s+", " ", regex=True).str.strip())
    df["base_model"] = df["type_norm"].str.replace(r"\s*KV\d+$", "", regex=True)
    df["kv_raw"] = df["type_norm"].str.extract(r"KV(\d+)$")[0].astype(int)
    df["throttle_pct"] = df["Throttle"].str.rstrip("%").astype(float)

    # Assign sweep ids: new sweep when throttle resets or model changes
    sweep, sweeps = 0, []
    prev_model, prev_thr = None, None
    for model, thr in zip(df["base_model"], df["throttle_pct"]):
        if prev_model is not None and (model != prev_model or thr <= prev_thr):
            sweep += 1
        sweeps.append(sweep)
        prev_model, prev_thr = model, thr
    df["sweep"] = sweeps

    first = df.groupby("sweep").first()
    last = df.groupby("sweep").last()
    # Autofill sometimes kept counting across sweeps (U13 II: KV65..75, then KV76..85
    # on the next prop). A sweep whose KV continues the previous one is the same motor.
    true_kv = {}
    for s in first.index:
        prev = s - 1
        continues = (prev in true_kv
                     and first.at[s, "base_model"] == first.at[prev, "base_model"]
                     and first.at[s, "kv_raw"] == last.at[prev, "kv_raw"] + 1)
        true_kv[s] = true_kv[prev] if continues else first.at[s, "kv_raw"]
    df["kv"] = df["sweep"].map(true_kv)
    df["prop"] = df["sweep"].map(first["Propeller"]).map(clean_prop_name)

    df["motor_id"] = (
        "tmotor-" + df["base_model"].str.lower().str.replace(r"[^a-z0-9]+", "", regex=True)
        + "-kv" + df["kv"].astype(str)
    )
    df["model"] = df["base_model"] + " KV" + df["kv"].astype(str)
    # Supply was a fixed bench PSU; ~4.15 V/cell maps 48 V -> 12S and ~99 V -> 24S
    df["cells"] = (df["Voltage (V)"] / 4.15).round().astype(int)
    dims = df["prop"].map(parse_prop)
    df["prop_diameter_in"] = dims.map(lambda d: d[0])
    df["prop_pitch_in"] = dims.map(lambda d: d[1])

    test_points = pd.DataFrame({
        "motor_id": df["motor_id"],
        "prop": df["prop"],
        "prop_diameter_in": df["prop_diameter_in"],
        "prop_pitch_in": df["prop_pitch_in"],
        "prop_mass_g": pd.NA,
        "cells": df["cells"],
        "voltage_v": df["Voltage (V)"],
        "throttle_pct": df["throttle_pct"],
        "thrust_g": df["Thrust (g)"],
        "current_a": df["Current (A)"],
        "power_w": df["Power (W)"],
        "rpm": df["RPM"],
        "torque_nm": df["Torque (N*m)"],
        "temp_c": df["Operating Temperature (℃)"],
    })

    motors = (
        df.groupby("motor_id")
        .agg(model=("model", "first"), kv=("kv", "first"),
             cells_min=("cells", "min"), cells_max=("cells", "max"))
        .reset_index()
    )
    motors.insert(1, "manufacturer", "T-Motor")
    # Not in the legacy file; fill from the datasheet before trusting mass-based results
    motors["mass_g"] = pd.NA
    motors["max_current_a"] = pd.NA
    motors["max_power_w"] = pd.NA
    motors["price_usd"] = pd.NA
    motors["synthetic"] = False
    motors["source"] = SOURCE
    motors["notes"] = "mass/limits not in legacy file - fill from datasheet"
    motors = motors[["motor_id", "manufacturer", "model", "kv", "mass_g", "cells_min", "cells_max",
                     "max_current_a", "max_power_w", "price_usd", "synthetic", "source", "notes"]]
    return motors, test_points


def main():
    legacy_csv = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_IN
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT
    motors, test_points = repair(legacy_csv)
    out_dir.mkdir(parents=True, exist_ok=True)
    motors.to_csv(out_dir / "motors.csv", index=False)
    test_points.to_csv(out_dir / "test_points.csv", index=False)

    print(f"{len(test_points)} test points -> {len(motors)} motors")
    summary = test_points.groupby(["motor_id", "prop", "cells"]).agg(
        points=("throttle_pct", "size"), thr_min=("throttle_pct", "min"), thr_max=("throttle_pct", "max"))
    print(summary.to_string())


if __name__ == "__main__":
    main()
