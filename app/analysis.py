"""
Question types beyond "find me a motor": lookup, compare, sweep and max payload.

Everything here is built on engine.evaluate_setup, so density, coaxial and constraint
logic live in one place. Every function returns the common table shape used by the
page and by export.py:

    {"title", "columns": [{"key", "label", "unit", "estimated"}], "rows": [...], "notes": [...], "inputs": {...}}
"""
import difflib
import re

from .data import Catalog, Setup
from .engine import air_density_ratio, evaluate_setup
from .schema import Requirements

IDENTITY_COLUMNS = [
    {"key": "model", "label": "Motor", "unit": None, "estimated": False},
    {"key": "prop", "label": "Prop", "unit": None, "estimated": False},
    {"key": "cells", "label": "Cells", "unit": "S", "estimated": False},
]

# key, label, unit, estimated, better ("min" / "max" / None)
_METRICS = [
    ("hover_throttle_pct", "Hover throttle", "%", False, None),
    ("hover_current_a", "Hover current per motor", "A", False, "min"),
    ("hover_power_w", "Hover power per motor", "W", False, "min"),
    ("hover_efficiency_gw", "Hover efficiency", "g/W", False, "max"),
    ("thrust_to_weight", "Thrust to weight", None, False, "max"),
    ("total_hover_current_a", "Total hover current", "A", False, "min"),
    ("est_max_temp_c", "Max motor temperature", "°C", True, "min"),
    ("flight_time_min", "Hover flight time", "min", False, "max"),
]
METRIC_COLUMNS = [{"key": k, "label": label, "unit": unit, "estimated": est} for k, label, unit, est, _ in _METRICS]
BETTER = {k: better for k, *_, better in _METRICS if better}
STATUS_COLUMNS = [
    {"key": "passed", "label": "Meets limits", "unit": None, "estimated": False},
    {"key": "reasons", "label": "Why not", "unit": None, "estimated": False},
]


# ---------- motor names -> setups ----------

def _tokens(text: str) -> list[str]:
    t = re.sub(r"\bkv\s+(\d)", r"kv\1", str(text).lower())
    return [x for x in re.split(r"[^a-z0-9.]+", t) if x]


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "", str(text).lower())


def _setup_text(s: Setup) -> str:
    """Manufacturer, model and prop with spaces and dashes removed ("U11-II KV90" -> "u11iikv90"), '|' between."""
    return "|".join(_compact(x) for x in (s.motor["manufacturer"], s.motor["model"], s.prop))


def _word_in(word: str, text: str) -> bool:
    """word occurs in text, and a number in it never runs into another digit (KV90 is not KV900)."""
    pattern = ("(?<![0-9])" if word[0].isdigit() else "") + re.escape(word) + ("(?![0-9])" if word[-1].isdigit() else "")
    return re.search(pattern, text) is not None


def resolve_setups(setups: list[Setup], names: list[str]) -> dict:
    """Match names as written by the user to setups. A setup matches when every word of the name appears in
    its manufacturer, model or prop, ignoring spaces and dashes ("U11 II" finds "U11II KV120").

    Returns {"matched": [Setup], "by_name": {name: [setup_id]}, "unmatched": {name: [closest model names]}}.
    Never guesses: a name with no match is reported with the closest model names instead.
    """
    matched: dict[str, Setup] = {}
    by_name: dict[str, list[str]] = {}
    unmatched: dict[str, list[str]] = {}
    models = sorted({str(s.motor["model"]) for s in setups})
    for name in names:
        want = _tokens(name)
        hits = [s for s in setups if want and all(_word_in(w, _setup_text(s)) for w in want)]
        if hits:
            by_name[name] = [s.setup_id for s in hits]
            for s in hits:
                matched.setdefault(s.setup_id, s)
        else:
            norm = {" ".join(_tokens(m)): m for m in models}
            close = difflib.get_close_matches(" ".join(want), list(norm), n=3, cutoff=0.3)
            unmatched[name] = [norm[c] for c in close]
    return {"matched": list(matched.values()), "by_name": by_name, "unmatched": unmatched}


# ---------- shared helpers ----------

def _row(e: dict) -> dict:
    row = {"setup_id": e["setup_id"], "model": e["model"], "prop": e["prop"], "cells": e["cells"]}
    row.update({c["key"]: e.get(c["key"]) for c in METRIC_COLUMNS})
    row["passed"] = "yes" if e["passed"] else "no"
    row["reasons"] = "; ".join(r["message"] for r in e["reasons"])
    return row


def _sigma(req: Requirements) -> float:
    return air_density_ratio(req.altitude_m, req.ambient_temp_c)


def _conditions_note(req: Requirements) -> str:
    return (f"{req.mass_kg:g} kg, {req.rotor_count} rotors, {req.altitude_m:g} m, {req.ambient_temp_c:g} °C "
            f"(air density {_sigma(req):.3f}× sea level)")


def _named(catalog: Catalog, names: list[str]) -> tuple[list[Setup], dict, list[str]]:
    if not names:
        raise ValueError("name at least one motor")
    res = resolve_setups(catalog.setups, names)
    notes = [f"'{n}' matched {len(ids)} setups" for n, ids in res["by_name"].items() if len(ids) > 1]
    syn = sorted({str(s.motor["model"]) for s in res["matched"] if s.motor["synthetic"]})
    if syn:
        notes.append(f"synthetic test motor, not a real product: {', '.join(syn)}")
    return res["matched"], res, notes


def _table(title: str, columns: list[dict], rows: list[dict], notes: list[str], inputs: dict) -> dict:
    return {"title": title, "columns": columns, "rows": rows, "notes": notes, "inputs": inputs}


# ---------- lookup and compare ----------

def lookup(catalog: Catalog, req: Requirements, names: list[str]) -> dict:
    """Named setups at the given conditions, shown whether or not they meet the limits."""
    setups, res, notes = _named(catalog, names)
    sigma = _sigma(req)
    rows = [_row(evaluate_setup(s, req, sigma)) for s in setups]
    title = f"{', '.join(names)} at {_conditions_note(req)}"
    table = _table(title, IDENTITY_COLUMNS + METRIC_COLUMNS + STATUS_COLUMNS, rows, notes,
                   {**req.model_dump(), "motors": names})
    return {"table": table, "resolved": res["by_name"], "unmatched": res["unmatched"]}


def compare(catalog: Catalog, req: Requirements, names: list[str]) -> dict:
    """Lookup plus the best setup per metric (ties go to the first)."""
    out = lookup(catalog, req, names)
    table = out["table"]
    table["title"] = "Compare " + table["title"]
    best = {}
    for key, better in BETTER.items():
        known = [r for r in table["rows"] if isinstance(r.get(key), (int, float))]
        if len(known) > 1:
            pick = (min if better == "min" else max)(known, key=lambda r: r[key])
            best[key] = pick["setup_id"]
    table["best"] = best
    return out
