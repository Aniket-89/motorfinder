"""
Catalog loading and data-quality checks.

Every sub-folder of data/ is one source and holds motors.csv + test_points.csv.
A "setup" is one tested combination of motor + prop + cell count; its throttle
sweep is the curve the engine interpolates.
"""
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Config

MOTOR_COLUMNS = ["motor_id", "manufacturer", "model", "kv", "mass_g", "cells_min", "cells_max",
                 "max_current_a", "max_power_w", "price_usd", "synthetic", "source", "notes"]
POINT_COLUMNS = ["motor_id", "prop", "prop_diameter_in", "prop_pitch_in", "prop_mass_g", "cells",
                 "voltage_v", "throttle_pct", "thrust_g", "current_a", "power_w", "rpm", "torque_nm", "temp_c"]
CURVE_COLUMNS = ["throttle_pct", "thrust_g", "current_a", "power_w", "rpm", "temp_c", "voltage_v"]


@dataclass
class Setup:
    setup_id: str
    motor: dict
    prop: str
    prop_diameter_in: float
    prop_pitch_in: float
    prop_mass_g: float          # NaN when unknown
    cells: int
    curve: dict[str, np.ndarray]  # sorted by thrust


@dataclass
class Catalog:
    motors: pd.DataFrame
    points: pd.DataFrame
    setups: list[Setup]
    issues: list[dict] = field(default_factory=list)


def _issue(issues, level, source, msg):
    issues.append({"level": level, "source": source, "message": msg})


def load_catalog(data_dir: Path = None) -> Catalog:
    data_dir = Path(data_dir or Config.DATA_DIR)
    issues: list[dict] = []
    motor_frames, point_frames = [], []

    # folders starting with "_" (the import inbox, rejected imports) are never part of the catalog
    for folder in sorted(p for p in data_dir.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
        m_path, p_path = folder / "motors.csv", folder / "test_points.csv"
        if not (m_path.exists() and p_path.exists()):
            _issue(issues, "warning", folder.name, "folder skipped: needs motors.csv and test_points.csv")
            continue
        m, p = pd.read_csv(m_path), pd.read_csv(p_path)
        for name, df, cols in (("motors.csv", m, MOTOR_COLUMNS), ("test_points.csv", p, POINT_COLUMNS)):
            missing = [c for c in cols if c not in df.columns]
            if missing:
                raise ValueError(f"{folder.name}/{name} missing columns: {missing}")
        m["dataset"], p["dataset"] = folder.name, folder.name
        motor_frames.append(m[MOTOR_COLUMNS + ["dataset"]])
        point_frames.append(p[POINT_COLUMNS + ["dataset"]])

    if not motor_frames:
        raise FileNotFoundError(f"No datasets found under {data_dir}")

    motors = pd.concat(motor_frames, ignore_index=True)
    points = pd.concat(point_frames, ignore_index=True)
    motors["synthetic"] = motors["synthetic"].astype(str).str.lower().isin(["true", "1", "yes"])

    dupes = motors[motors.duplicated("motor_id", keep=False)]
    for mid in dupes["motor_id"].unique():
        _issue(issues, "error", "catalog", f"motor_id {mid} defined in several datasets; first one wins")
    motors = motors.drop_duplicates("motor_id")

    orphans = set(points["motor_id"]) - set(motors["motor_id"])
    for mid in sorted(orphans):
        _issue(issues, "error", "catalog", f"test points reference unknown motor_id {mid}; ignored")
    points = points[~points["motor_id"].isin(orphans)]

    for _, m in motors[motors["mass_g"].isna()].iterrows():
        _issue(issues, "warning", m["motor_id"], "motor mass unknown: dry-mode AUW and mass ranking will undercount it")

    motor_lookup = motors.set_index("motor_id").to_dict("index")
    setups = []
    for (mid, prop, cells), g in points.groupby(["motor_id", "prop", "cells"], sort=True):
        sid = f"{mid}|{prop}|{int(cells)}S"
        g = g.sort_values("throttle_pct")
        if len(g) < 3:
            _issue(issues, "error", sid, f"only {len(g)} test points; need 3+ to interpolate")
            continue
        if g["throttle_pct"].duplicated().any():
            _issue(issues, "error", sid, "duplicate throttle values; setup skipped")
            continue
        if not np.all(np.diff(g["thrust_g"].to_numpy()) > 0):
            _issue(issues, "error", sid, "thrust does not increase with throttle (typo or mixed sweeps?); setup skipped")
            continue
        vi = g["voltage_v"] * g["current_a"]
        bad = ((g["power_w"] - vi).abs() / g["power_w"]) > 0.15
        if bad.any():
            _issue(issues, "warning", sid,
                   f"power differs >15% from V×I at throttle {g.loc[bad, 'throttle_pct'].tolist()}")

        g = g.sort_values("thrust_g")
        motor = dict(motor_lookup[mid], motor_id=mid)
        setups.append(Setup(
            setup_id=sid, motor=motor, prop=prop,
            prop_diameter_in=float(g["prop_diameter_in"].iloc[0]),
            prop_pitch_in=float(g["prop_pitch_in"].iloc[0]),
            prop_mass_g=float(g["prop_mass_g"].iloc[0]) if pd.notna(g["prop_mass_g"].iloc[0]) else float("nan"),
            cells=int(cells),
            curve={c: g[c].to_numpy(dtype=float) for c in CURVE_COLUMNS},
        ))

    return Catalog(motors=motors, points=points, setups=setups, issues=issues)
