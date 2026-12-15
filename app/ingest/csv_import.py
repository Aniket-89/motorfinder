"""
Turn a CSV/TSV from a thrust stand or a spreadsheet into the catalog schema.

Handles: header-based column detection with units ("Thrust (kgf)", "ESC signal (µs)"),
unit conversion to g / A / V / W / N·m / °C, throttle given as %, 0..1 or PWM µs,
thrust-stand logs with many samples per throttle step (averaged), several sweeps in
one file (split where throttle resets or motor/prop changes), and spreadsheet
autofill damage ("KV120, KV121, KV122..." on one motor), which is repaired and reported.
"""
import io
import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..data import MOTOR_COLUMNS, POINT_COLUMNS

# Patterns are tried in priority order against the lower-cased full header, e.g. "thrust (kgf)".
FIELD_PATTERNS: dict[str, list[str]] = {
    "throttle": [r"^throttle", r"esc signal", r"^pwm", r"^esc\b", r"input signal", r"^signal", r"^command"],
    "thrust": [r"^thrust", r"\bthrust\b", r"^lift\b", r"^pull\b"],
    "current": [r"^current", r"\bcurrent\b", r"^amps?\b", r"^i\b"],
    "voltage": [r"^voltage", r"\bvoltage\b", r"^volts?\b", r"^v\b", r"^u\b"],
    "power": [r"electrical power", r"input power", r"^power\b", r"^watts?\b", r"\bpower\b"],
    "rpm": [r"optical", r"^rpm\b", r"\brpm\b", r"^speed", r"rotation"],
    "torque": [r"^torque", r"\btorque\b"],
    "temp": [r"^temp", r"temperature"],
    "model": [r"^type$", r"^motor$", r"^model\b", r"^motor (model|type|name)", r"^item"],
    "prop": [r"^prop", r"propeller"],
    "kv": [r"^kv$"],
}
# A column containing one of these is never used for the field (e.g. Tyto's "Mechanical Power")
FIELD_EXCLUDE = {"power": r"mechanical|efficien", "temp": r"ambient", "current": r"\bmax\b", "rpm": r"electrical speed"}
# Recognized but intentionally unused, so they don't show up as "unmapped"
IGNORED = [r"efficien", r"g/w", r"^time", r"^date", r"^#$", r"^no\.?$", r"^index", r"ambient", r"mechanical"]

NUMERIC_FIELDS = ["throttle", "thrust", "current", "voltage", "power", "rpm", "torque", "temp", "kv"]

UNIT_FACTORS = {
    "thrust": {"g": 1, "gf": 1, "gram": 1, "grams": 1, "kg": 1000, "kgf": 1000, "n": 1000 / 9.80665,
               "lbf": 453.592, "lb": 453.592, "lbs": 453.592, "oz": 28.3495, "ozf": 28.3495},
    "current": {"a": 1, "amp": 1, "amps": 1, "ma": 0.001},
    "voltage": {"v": 1, "volt": 1, "volts": 1, "mv": 0.001},
    "power": {"w": 1, "watt": 1, "watts": 1, "kw": 1000},
    "torque": {"nm": 1, "n m": 1, "n*m": 1, "n·m": 1, "n.m": 1, "nmm": 0.001, "n mm": 0.001,
               "kgfcm": 0.0980665, "kgf cm": 0.0980665, "kgf*cm": 0.0980665, "ozin": 0.00706155, "oz in": 0.00706155},
    "rpm": {"rpm": 1, "rev/min": 1, "1/min": 1},
    "temp": {"c": 1, "°c": 1, "℃": 1, "degc": 1, "f": "F", "°f": "F", "℉": "F"},
}
DEFAULT_UNIT = {"thrust": "g", "current": "a", "voltage": "v", "power": "w", "torque": "nm", "rpm": "rpm", "temp": "c"}

COMMON_CELL_COUNTS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 24]
PWM_MIN_US, PWM_MAX_US = 1000.0, 2000.0
NOMINAL_V_PER_CELL = 3.8   # LiPo/Li-ion under load mid-flight


class ImportProblem(ValueError):
    """The file can't be turned into test points; the message says what is missing."""


@dataclass
class ImportResult:
    motors: pd.DataFrame
    points: pd.DataFrame
    mapping: list[dict]                       # [{field, column, unit}]
    columns: list[str]
    unmapped: list[str]
    notes: list[str] = field(default_factory=list)
    repairs: list[dict] = field(default_factory=list)   # autofill repairs, shown in review


def normalize_text(s) -> str:
    """NFKC turns 'Ⅱ' into 'II'; also collapses whitespace."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s))).strip()


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalize_text(s).lower()).strip("-")


def compact_key(manufacturer: str, model: str) -> str:
    """Spelling-insensitive identity: 'T-Motor'+'U11-Ⅱ KV120' == 'TMotor'+'U11 II KV120'."""
    return re.sub(r"[^a-z0-9]", "", normalize_text(f"{manufacturer}{model}").lower())


def split_header(header: str) -> tuple[str, str | None]:
    """'Thrust (kgf)' -> ('thrust', 'kgf');  'Current [mA]' -> ('current', 'ma');  'RPM' -> ('rpm', None)."""
    h = normalize_text(header).lower()
    m = re.match(r"^(.*?)[\s_]*[\(\[]\s*([^\)\]]*)\s*[\)\]]\s*$", h)
    if m:
        return m.group(1).strip(), m.group(2).strip().replace("μ", "µ") or None
    return h, None


def detect_mapping(columns: list[str]) -> dict[str, str]:
    taken: set[str] = set()
    mapping: dict[str, str] = {}
    for fld, patterns in FIELD_PATTERNS.items():
        exclude = FIELD_EXCLUDE.get(fld)
        for pat in patterns:
            hit = next((c for c in columns if c not in taken
                        and re.search(pat, normalize_text(c).lower())
                        and not (exclude and re.search(exclude, normalize_text(c).lower()))), None)
            if hit:
                mapping[fld] = hit
                taken.add(hit)
                break
    return mapping


def read_table(text: str) -> pd.DataFrame:
    text = text.lstrip("﻿")
    try:
        df = pd.read_csv(io.StringIO(text), sep=None, engine="python")
    except Exception as e:  # pandas raises several parser error types
        raise ImportProblem(f"Couldn't read the file as a table: {e}") from e
    df = df.dropna(how="all").dropna(axis=1, how="all")
    df.columns = [str(c).strip() for c in df.columns]
    if df.empty:
        raise ImportProblem("The file has no data rows.")
    return df


def to_number(series: pd.Series) -> pd.Series:
    s = series.astype(str).str.strip().str.replace("%", "", regex=False).str.replace(" ", "", regex=False)
    # decimal comma only when there is no dot anywhere in the column (avoids eating thousands separators)
    if not s.str.contains(r"\.", regex=True).any():
        s = s.str.replace(",", ".", regex=False)
    return pd.to_numeric(s, errors="coerce")


def convert_unit(fld: str, values: pd.Series, unit: str | None, notes: list[str]) -> tuple[pd.Series, str]:
    unit = (unit or DEFAULT_UNIT.get(fld, "")).lower()
    factors = UNIT_FACTORS.get(fld)
    if not factors:
        return values, unit
    factor = factors.get(unit) or factors.get(unit.replace(" ", "")) or factors.get(unit.replace("·", "*"))
    if factor is None:
        notes.append(f"Unknown {fld} unit '{unit}', assumed {DEFAULT_UNIT[fld]}")
        return values, DEFAULT_UNIT[fld]
    if factor == "F":
        return (values - 32) * 5 / 9, unit
    return values * factor, unit


def convert_throttle(values: pd.Series, unit: str | None, notes: list[str]) -> tuple[pd.Series, str]:
    v = values.dropna()
    unit_l = (unit or "").lower()
    if unit_l in ("µs", "us", "μs", "pwm") or (len(v) and v.min() >= 800 and v.max() <= 2200):
        notes.append(f"Throttle read as PWM: {PWM_MIN_US:.0f}–{PWM_MAX_US:.0f} µs mapped to 0–100%")
        return (values - PWM_MIN_US) / (PWM_MAX_US - PWM_MIN_US) * 100, "µs"
    if len(v) and v.max() <= 1.0:
        notes.append("Throttle read as a 0–1 fraction and converted to %")
        return values * 100, "fraction"
    return values, "%"


_TAIL_INT = re.compile(r"^(.*?)(\d+)(\D*)$")


def _is_increment(prev: str, cur: str) -> bool:
    a, b = _TAIL_INT.match(prev), _TAIL_INT.match(cur)
    return bool(a and b and a.group(1) == b.group(1) and a.group(3) == b.group(3)
                and int(b.group(2)) == int(a.group(2)) + 1)


def repair_autofill(values: pd.Series, column: str, min_run: int = 3) -> tuple[pd.Series, list[dict]]:
    """Collapse runs like 'KV120, KV121, KV122' (spreadsheet drag-fill) to the run's first value."""
    vals = values.astype(str).tolist()
    out = list(vals)
    repairs = []
    start = 0
    for i in range(1, len(vals) + 1):
        if i < len(vals) and _is_increment(vals[i - 1], vals[i]):
            continue
        if i - start >= min_run:
            for j in range(start, i):
                out[j] = vals[start]
            repairs.append({"column": column, "rows": f"{start + 2}–{i + 1}", "from": f"{vals[start]} … {vals[i - 1]}",
                            "to": vals[start], "count": i - start})
        start = i
    return pd.Series(out, index=values.index), repairs


def parse_prop_size(prop: str) -> tuple[float, float] | None:
    """'T-MOTOR 26*8.5" CF' -> (26, 8.5); '10x4.5' -> (10, 4.5); 'G32*11' -> (32, 11)."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)", str(prop), re.I)
    if m:
        return float(m.group(1)), float(m.group(2))
    # model-style names that carry only the diameter: "P12", "G32", 'NS 22"' -> (12, nan)
    m = re.fullmatch(r"(?:[A-Z]{1,3}\s*)?(\d{1,2}(?:\.\d)?)\s*(?:\"|in|inch)?(?:\s*CF)?", norm_prop := str(prop).strip(), re.I)
    return (float(m.group(1)), float("nan")) if m and norm_prop else None


def infer_cells(voltage: float) -> int | None:
    """Pick the common pack size whose per-cell voltage is plausible (3.4–4.35 V), closest to 3.95 V."""
    if not voltage or np.isnan(voltage):
        return None
    options = [n for n in COMMON_CELL_COUNTS if 3.4 <= voltage / n <= 4.35]
    return min(options, key=lambda n: abs(voltage / n - 3.95)) if options else None


def _meta(meta: dict, key: str):
    v = (meta or {}).get(key)
    return None if v in (None, "") else v


def parse_table(text: str, filename: str, meta: dict | None = None,
                mapping_override: dict | None = None, unit_override: dict | None = None,
                repair: bool = True) -> ImportResult:
    """repair=False skips autofill repair, for machine-generated tables (e.g. a manufacturer's site)."""
    meta = meta or {}
    df = read_table(text)
    columns = list(df.columns)
    notes: list[str] = []
    repairs: list[dict] = []

    mapping = detect_mapping(columns)
    for fld, col in (mapping_override or {}).items():
        if col in (None, ""):
            mapping.pop(fld, None)
        elif col in columns:
            mapping[fld] = col
    for fld in ("throttle", "thrust"):
        if fld not in mapping:
            raise ImportProblem(f"No {fld} column found. Columns in the file: {', '.join(columns)}. "
                                f"Pick the {fld} column in the mapping.")

    n = pd.DataFrame(index=df.index)
    mapping_info = []
    for fld in NUMERIC_FIELDS:
        col = mapping.get(fld)
        if not col:
            continue
        values = to_number(df[col])
        unit = (unit_override or {}).get(fld) or split_header(col)[1]
        if fld == "throttle":
            values, unit = convert_throttle(values, unit, notes)
        elif fld in UNIT_FACTORS:
            values, unit = convert_unit(fld, values, unit, notes)
        n[fld] = values
        mapping_info.append({"field": fld, "column": col, "unit": unit})

    for fld in ("model", "prop"):
        col = mapping.get(fld)
        if col:
            text_vals = df[col].ffill().map(normalize_text)
            if repair:
                text_vals, reps = repair_autofill(text_vals, col)
                repairs += reps
            n[fld] = text_vals
            mapping_info.append({"field": fld, "column": col, "unit": None})
    for r in repairs:
        notes.append(f"Repaired spreadsheet autofill in '{r['column']}' rows {r['rows']}: "
                     f"{r['from']} → {r['to']}")

    # Motor and prop identity: per-row columns win, the form fills the gaps
    if "model" not in n:
        if not _meta(meta, "model"):
            raise ImportProblem("The file has no motor model column. Enter the motor model.")
        n["model"] = normalize_text(meta["model"])
    if "prop" not in n:
        prop = _meta(meta, "prop")
        if not prop and _meta(meta, "prop_diameter_in"):
            prop = f'{float(meta["prop_diameter_in"]):g}x{float(meta.get("prop_pitch_in") or 0):g}'
        if not prop:
            raise ImportProblem("The file has no propeller column. Enter the propeller (e.g. 22x6.6).")
        n["prop"] = normalize_text(prop)

    before = len(n)
    n = n.dropna(subset=["throttle", "thrust"])
    n["thrust"] = n["thrust"].abs()            # stands log pull or push as negative depending on mounting
    n = n[n["throttle"] > 0]
    if len(n) < before:
        notes.append(f"Ignored {before - len(n)} rows without throttle/thrust or at zero throttle")
    if n.empty:
        raise ImportProblem("No rows with both throttle and thrust values.")

    if "voltage" not in n:
        v = _meta(meta, "voltage_v")
        if v is None and _meta(meta, "cells"):
            v = float(meta["cells"]) * 3.95
            notes.append(f"No voltage column: assumed {v:.1f} V ({meta['cells']}S × 3.95 V)")
        if v is None:
            raise ImportProblem("No voltage column. Enter the test voltage or the cell count.")
        n["voltage"] = float(v)
    if "power" not in n and "current" in n:
        n["power"] = n["voltage"] * n["current"]
        notes.append("Power computed from voltage × current")
    if "current" not in n and "power" in n:
        n["current"] = n["power"] / n["voltage"]
        notes.append("Current computed from power ÷ voltage")
    if "current" not in n:
        raise ImportProblem("Need a current or power column; neither was found.")

    # Sweeps: new one where motor/prop changes or throttle drops back
    key = n["model"] + "\u0000" + n["prop"]
    new_sweep = (key != key.shift()) | (n["throttle"] < n["throttle"].shift() - 0.5)
    n["sweep"] = new_sweep.cumsum()

    rows, averaged, dropped_sweeps = [], 0, 0
    sweeps_by_setup: dict[tuple, pd.DataFrame] = {}
    for _, g in n.groupby("sweep", sort=True):
        g = g.copy()
        g["step"] = g["throttle"].round(1)
        numeric = [c for c in NUMERIC_FIELDS if c in g and c != "throttle"]
        agg = g.groupby("step")[numeric].mean().reset_index().rename(columns={"step": "throttle"})
        if len(agg) < len(g):
            averaged += len(g) - len(agg)
        model, prop = g["model"].iloc[0], g["prop"].iloc[0]
        cells = int(meta["cells"]) if _meta(meta, "cells") else infer_cells(float(agg["voltage"].median()))
        setup = (model, prop, cells)
        # The same setup twice: a ramp up and down, or the same pack tested at two charge levels.
        # Keep the sweep nearest nominal voltage (a full pack flatters thrust), then the longer one.
        if setup in sweeps_by_setup:
            dropped_sweeps += 1
            prev = sweeps_by_setup[setup]

            def rank(a):
                per_cell = float(a["voltage"].median()) / cells if cells else 0
                return (round(abs(per_cell - NOMINAL_V_PER_CELL), 2), -len(a))
            if rank(agg) >= rank(prev):
                kept, other = prev, agg
            else:
                kept, other = agg, prev
                sweeps_by_setup[setup] = agg
            if abs(float(kept["voltage"].median()) - float(other["voltage"].median())) > 0.5:
                notes.append(f"{model} with {prop}: tested at {float(kept['voltage'].median()):.1f} V and "
                             f"{float(other['voltage'].median()):.1f} V; kept {float(kept['voltage'].median()):.1f} V "
                             f"(closest to nominal {NOMINAL_V_PER_CELL} V per cell)")
            continue
        sweeps_by_setup[setup] = agg

    if averaged:
        notes.append(f"Averaged {averaged} repeated samples at the same throttle step")
    if dropped_sweeps:
        notes.append(f"{dropped_sweeps} repeated sweep(s) of the same motor, prop and cell count left out (one curve per setup)")

    manufacturer = normalize_text(_meta(meta, "manufacturer") or "")
    if not manufacturer:
        raise ImportProblem("Enter the manufacturer.")
    models = sorted({m for m, _, _ in sweeps_by_setup})
    single = len(models) == 1

    for (model, prop, cells), agg in sweeps_by_setup.items():
        size = parse_prop_size(prop)
        dia = float(_meta(meta, "prop_diameter_in") or (size[0] if size else np.nan))
        pitch = float(_meta(meta, "prop_pitch_in") or (size[1] if size else np.nan))
        for _, r in agg.iterrows():
            rows.append({
                "motor_id": slugify(f"{manufacturer} {model}"), "prop": prop,
                "prop_diameter_in": dia, "prop_pitch_in": pitch,
                "prop_mass_g": float(meta["prop_mass_g"]) if _meta(meta, "prop_mass_g") else np.nan,
                "cells": cells if cells is not None else np.nan,
                "voltage_v": round(float(r["voltage"]), 3), "throttle_pct": round(float(r["throttle"]), 2),
                "thrust_g": round(float(r["thrust"]), 1), "current_a": round(float(r["current"]), 3),
                "power_w": round(float(r["power"]), 1),
                "rpm": round(float(r["rpm"])) if "rpm" in r and pd.notna(r["rpm"]) else np.nan,
                "torque_nm": round(float(r["torque"]), 4) if "torque" in r and pd.notna(r["torque"]) else np.nan,
                "temp_c": round(float(r["temp"]), 1) if "temp" in r and pd.notna(r["temp"]) else np.nan,
            })
    points = pd.DataFrame(rows, columns=POINT_COLUMNS)

    motor_rows = []
    for model in models:
        kv = _meta(meta, "kv")
        if kv is None:
            m = re.search(r"kv\s*(\d+)", model, re.I)
            kv = int(m.group(1)) if m else (n.loc[n["model"] == model, "kv"].median() if "kv" in n else np.nan)
        motor_rows.append({
            "motor_id": slugify(f"{manufacturer} {model}"), "manufacturer": manufacturer, "model": model,
            "kv": kv, "mass_g": _meta(meta, "mass_g") if single else None,
            "cells_min": None, "cells_max": None,
            "max_current_a": _meta(meta, "max_current_a") if single else None,
            "max_power_w": None, "price_usd": None, "synthetic": False, "source": filename, "notes": "",
        })
    if not single and (_meta(meta, "mass_g") or _meta(meta, "max_current_a")):
        notes.append(f"File has {len(models)} motors, so mass and current rating weren't applied; set them per motor in review")
    motors = pd.DataFrame(motor_rows, columns=MOTOR_COLUMNS)
    for i, row in motors.iterrows():
        cells = points.loc[points["motor_id"] == row["motor_id"], "cells"].dropna()
        motors.at[i, "cells_min"] = int(cells.min()) if len(cells) else None
        motors.at[i, "cells_max"] = int(cells.max()) if len(cells) else None

    used = set(mapping.values())
    unmapped = [c for c in columns if c not in used and not any(re.search(p, normalize_text(c).lower()) for p in IGNORED)]
    return ImportResult(motors=motors, points=points, mapping=mapping_info, columns=columns,
                        unmapped=unmapped, notes=notes, repairs=repairs)
