"""
Command-line front end to the propulsion calculator, for Claude (Cowork / Claude Code) or a terminal.

No web server, no language model: the caller decides the question, this runs the deterministic
engine on the measured thrust curves and prints the answer as Markdown (or JSON).

  python cli.py motors --search "U11 II"            # find motor names and setups in the catalog
  python cli.py schema                               # every question field with its meaning
  python cli.py ask --json '{"requirements": {"mass_kg": 10, "rotor_count": 4}}'
  python cli.py ask --file question.json --xlsx out.xlsx --csv out.csv
  python cli.py ask --format json --json '...'       # full result as JSON

Exit codes: 0 ok, 1 nothing found, 2 bad input or a question that can't be answered.
"""
import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from app.analysis import resolve_setups, run_question
from app.data import load_catalog
from app.export import header_label, to_csv, to_xlsx
from app.schema import Question

INTENT_TITLES = {"select": "Find motors", "lookup": "Lookup", "compare": "Comparison",
                 "sweep": "Sweep", "max_payload": "Max payload"}

# shortlist columns: (result key, header, decimals)
SHORTLIST = [("rank", "Rank", 0), ("model", "Motor", None), ("prop", "Prop", None), ("cells", "Cells", 0),
             ("hover_throttle_pct", "Hover throttle %", 1), ("hover_current_a", "Hover A/motor", 1),
             ("hover_efficiency_gw", "g/W", 2), ("thrust_to_weight", "T/W", 2),
             ("total_hover_current_a", "Total hover A", 0), ("est_max_temp_c", "Max temp °C (est.)", 0),
             ("flight_time_min", "Hover min", 1)]


def _fmt(v, decimals=1):
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return f"{v:.{decimals}f}" if decimals is not None else f"{v:g}"
    return str(v).replace("|", "/").replace("\n", " ")


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


_DECIMALS = {"hover_efficiency_gw": 2, "thrust_to_weight": 2, "max_auw_kg": 2, "payload_kg": 2, "cells": 0}


def _table_md(table: dict) -> str:
    cols = table["columns"]
    best = table.get("best", {})
    rows = []
    for r in table["rows"]:
        cells = []
        for c in cols:
            text = _fmt(r.get(c["key"]), _DECIMALS.get(c["key"].split("@")[0], 1))
            cells.append(f"**{text}**" if best.get(c["key"]) == r.get("setup_id") else text)
        rows.append(cells)
    return _md_table([header_label(c) for c in cols], rows)


def _selection_md(sel: dict) -> str:
    out = [f"Air density {sel['air_density_ratio']:.3f}× sea level. "
           f"{sel['counts']['passed']} of {sel['counts']['evaluated']} setups meet every limit.", "",
           sel["summary"], ""]
    if sel["results"]:
        out.append(_md_table([h for _, h, _ in SHORTLIST],
                             [[_fmt(r.get(k), d) for k, _, d in SHORTLIST] for r in sel["results"]]))
    if sel["rejection_summary"]:
        out += ["", "Rejected, by reason: " + ", ".join(f"{k} {v}" for k, v in sel["rejection_summary"].items())]
    out += [f"- {n}" for n in sel["notes"]]
    return "\n".join(out)


def _result_md(q: Question, result: dict) -> str:
    title = INTENT_TITLES[q.intent]
    if q.intent == "select":
        return f"# {title}\n\n{_selection_md(result['selection'])}\n"
    t = result["table"]
    out = [f"# {title}: {t['title']}", ""]
    for name, close in result.get("unmatched", {}).items():
        out.append(f"- No motor matches '{name}'." + (f" Closest: {', '.join(close)}." if close else ""))
    out += [f"- {n}" for n in t["notes"]]
    out += ["", _table_md(t) if t["rows"] else "(no rows)", "",
            "Columns marked (estimated) are estimates. 'out of range' means outside the tested curve; "
            "nothing is extrapolated."]
    return "\n".join(out) + "\n"


def _load_question(args) -> Question:
    raw = args.json if args.json is not None else Path(args.file).read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"question is not valid JSON: {e}") from None
    return Question.model_validate(data)


def cmd_ask(args) -> int:
    try:
        q = _load_question(args)
        result = run_question(load_catalog(), q)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        print(f"Invalid question: {problems}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as e:
        print(f"Can't answer: {e}", file=sys.stderr)
        return 2

    saved = []
    table = result.get("table")
    if (args.xlsx or args.csv) and table is None:
        print("Export needs a table: use lookup, compare, sweep or max_payload", file=sys.stderr)
        return 2
    if args.xlsx:
        Path(args.xlsx).write_bytes(to_xlsx(table))
        saved.append(args.xlsx)
    if args.csv:
        Path(args.csv).write_bytes(("﻿" + to_csv(table)).encode("utf-8"))
        saved.append(args.csv)

    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    else:
        print(_result_md(q, result))
        for path in saved:
            print(f"Saved {path}")
    return 0


def cmd_motors(args) -> int:
    cat = load_catalog()
    setups = cat.setups
    if args.search:
        res = resolve_setups(setups, [args.search])
        if not res["matched"]:
            close = res["unmatched"].get(args.search, [])
            print(f"No motor matches '{args.search}'." + (f" Closest: {', '.join(close)}." if close else ""))
            return 1
        setups = res["matched"]
    rows = [[str(s.motor["manufacturer"]), str(s.motor["model"]), s.prop, f"{s.cells}S",
             _fmt(s.motor.get("mass_g"), 0), "yes" if s.motor["synthetic"] else "no"]
            for s in sorted(setups, key=lambda s: (str(s.motor["model"]), s.prop, s.cells))]
    print(_md_table(["Maker", "Motor", "Prop", "Cells", "Motor g", "Synthetic"], rows))
    print(f"\n{len(rows)} setups")
    return 0


def cmd_schema(_args) -> int:
    schema = Question.model_json_schema()
    defs = schema.get("$defs", {})
    print("# Question fields\n")
    for name, spec in schema["properties"].items():
        if name != "requirements":
            print(f"- `{name}`: {spec.get('description', '')}")
    print("\n## sweep (SweepSpec)\n")
    for name, spec in defs["SweepSpec"]["properties"].items():
        print(f"- `{name}`: {spec.get('description', '')}")
    print("\n## requirements (all optional; unset limits are off)\n")
    for name, spec in defs["Requirements"]["properties"].items():
        default = spec.get("default")
        print(f"- `{name}` (default {json.dumps(default, ensure_ascii=False)}): {spec.get('description', '')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    ask = sub.add_parser("ask", help="run a question (select, lookup, compare, sweep, max_payload)")
    src = ask.add_mutually_exclusive_group(required=True)
    src.add_argument("--json", help="question as a JSON string")
    src.add_argument("--file", help="path to a JSON file with the question")
    ask.add_argument("--xlsx", help="also save the result table as an Excel file")
    ask.add_argument("--csv", help="also save the result table as CSV")
    ask.add_argument("--format", choices=["md", "json"], default="md")
    ask.set_defaults(fn=cmd_ask)

    motors = sub.add_parser("motors", help="list catalog setups, or search by motor name")
    motors.add_argument("--search", help='motor name as written, e.g. "U11 II" or "MN801S KV120"')
    motors.set_defaults(fn=cmd_motors)

    sub.add_parser("schema", help="list every question field").set_defaults(fn=cmd_schema)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
