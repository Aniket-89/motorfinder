"""
Checks run on every staged import. 'error' blocks approval; 'warning' needs a human look.
Each issue names the motor and, when relevant, the setup (prop + cells) it concerns.
"""
import math

import numpy as np
import pandas as pd

from .csv_import import compact_key


def _issue(level, code, message, motor_id=None, setup=None):
    return {"level": level, "code": code, "message": message, "motor_id": motor_id, "setup": setup}


def _blank(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and not v.strip())


def check_batch(motors: pd.DataFrame, points: pd.DataFrame, catalog_motors: pd.DataFrame | None = None,
                target_dataset: str | None = None) -> list[dict]:
    issues: list[dict] = []

    # --- motors ---
    if motors["motor_id"].duplicated().any():
        for mid in motors.loc[motors["motor_id"].duplicated(), "motor_id"]:
            issues.append(_issue("error", "duplicate_motor", "Motor listed twice in this import", mid))
    for _, m in motors.iterrows():
        mid = m["motor_id"]
        for col, label in (("motor_id", "motor id"), ("manufacturer", "manufacturer"), ("model", "model")):
            if _blank(m[col]):
                issues.append(_issue("error", "missing_field", f"Missing {label}", mid))
        if _blank(m["kv"]):
            issues.append(_issue("warning", "missing_kv", "KV unknown", mid))
        if _blank(m["mass_g"]):
            issues.append(_issue("warning", "missing_mass", "Motor mass unknown: weight-based limits and dry-mass mode can't use it", mid))
        if _blank(m["max_current_a"]):
            issues.append(_issue("warning", "missing_rating", "Rated max current unknown: the motor-rating limit can't check it", mid))
        if points[points["motor_id"] == mid].empty:
            issues.append(_issue("error", "no_points", "No test points for this motor", mid))

        if catalog_motors is not None and len(catalog_motors):
            same_id = catalog_motors[catalog_motors["motor_id"] == mid]
            if len(same_id):
                ds = same_id["dataset"].iloc[0]
                if target_dataset and ds != target_dataset:
                    issues.append(_issue("error", "id_conflict",
                                         f"This motor id already exists in dataset '{ds}'. Approve into '{ds}' to update it, or change the id.", mid))
                else:
                    issues.append(_issue("warning", "will_update",
                                         f"Already in the catalog (dataset '{ds}'): approving updates it and replaces matching setups", mid))
            else:
                key = compact_key(str(m["manufacturer"]), str(m["model"]))
                twins = catalog_motors[[compact_key(str(a), str(b)) == key
                                        for a, b in zip(catalog_motors["manufacturer"], catalog_motors["model"])]]
                if len(twins):
                    issues.append(_issue("warning", "possible_duplicate",
                                         f"Looks like '{twins['motor_id'].iloc[0]}' already in the catalog under a different id. "
                                         f"Use that id to add these setups to it instead of creating a second copy.", mid))

    # --- setups ---
    orphan = set(points["motor_id"]) - set(motors["motor_id"])
    for mid in sorted(orphan):
        issues.append(_issue("error", "orphan_points", "Test points for a motor that isn't in this import", mid))

    kv_by_id = dict(zip(motors["motor_id"], motors["kv"]))
    for (mid, prop, cells), g in points.groupby(["motor_id", "prop", "cells"], dropna=False):
        setup = f"{prop}, {int(cells)}S" if not _blank(cells) else f"{prop}, ?S"
        g = g.sort_values("throttle_pct")
        thr, thrust = g["throttle_pct"].to_numpy(float), g["thrust_g"].to_numpy(float)
        cur, volt, pw = g["current_a"].to_numpy(float), g["voltage_v"].to_numpy(float), g["power_w"].to_numpy(float)

        if _blank(cells):
            issues.append(_issue("error", "missing_cells", "Cell count unknown: enter it for this setup", mid, setup))
        if np.isnan(g["prop_diameter_in"].to_numpy(float)).any():
            issues.append(_issue("error", "missing_prop_size", "Prop diameter unknown: needed for frame-size limits", mid, setup))
        if len(g) < 3:
            issues.append(_issue("error", "too_few_points", f"Only {len(g)} throttle steps; need at least 3 to interpolate", mid, setup))
        if pd.Series(thr).duplicated().any():
            issues.append(_issue("error", "duplicate_throttle", "The same throttle value appears twice", mid, setup))
        if (thr < 0).any() or (thr > 100.5).any():
            issues.append(_issue("error", "throttle_range", f"Throttle outside 0–100% ({thr.min():g} to {thr.max():g})", mid, setup))
        if len(thrust) > 1 and not np.all(np.diff(thrust) > 0):
            bad = [f"{thr[i + 1]:g}%" for i in np.where(np.diff(thrust) <= 0)[0]]
            issues.append(_issue("error", "thrust_not_increasing",
                                 f"Thrust doesn't rise with throttle at {', '.join(bad[:5])}: a typo, or two sweeps mixed together", mid, setup))
        if len(thr) and thr.max() < 95:
            issues.append(_issue("warning", "no_full_throttle",
                                 f"Highest tested throttle is {thr.max():g}%: max thrust and peak current will be underestimated", mid, setup))

        # unit sanity
        dia = g["prop_diameter_in"].iloc[0]
        if len(thrust) and thrust.max() < 50 and not _blank(dia) and dia >= 5:
            issues.append(_issue("error", "thrust_units",
                                 f"Max thrust is only {thrust.max():g} g with a {dia:g}\" prop: the thrust column is probably in kg", mid, setup))
        if len(cur) and np.nanmax(cur) > 500:
            issues.append(_issue("error", "current_units", f"Current reaches {np.nanmax(cur):g} A: probably mA", mid, setup))
        with np.errstate(divide="ignore", invalid="ignore"):
            mismatch = np.abs(pw - volt * cur) / pw > 0.15
        if np.nan_to_num(mismatch).any():
            issues.append(_issue("warning", "power_mismatch",
                                 f"Power differs >15% from voltage × current at {', '.join(f'{t:g}%' for t in thr[mismatch][:5])}", mid, setup))
        cells_val = None if _blank(cells) else int(cells)
        if cells_val and len(volt):
            per_cell = np.nanmedian(volt) / cells_val
            if not 3.3 <= per_cell <= 4.4:
                issues.append(_issue("warning", "cells_voltage",
                                     f"{np.nanmedian(volt):.1f} V on {cells_val}S is {per_cell:.2f} V per cell: check the cell count", mid, setup))

        kv = kv_by_id.get(mid)
        rpm = g["rpm"].to_numpy(float)
        if not _blank(kv) and len(rpm) and not np.isnan(rpm).all():
            top = int(np.nanargmax(thr))
            if not np.isnan(rpm[top]) and volt[top] > 0:
                ratio = rpm[top] / (float(kv) * volt[top] * thr[top] / 100)
                if not 0.45 <= ratio <= 1.1:
                    issues.append(_issue("warning", "kv_mismatch",
                                         f"At {thr[top]:g}% the rpm is {ratio:.0%} of KV × voltage × throttle: KV, voltage or rpm may be wrong", mid, setup))
    return issues
