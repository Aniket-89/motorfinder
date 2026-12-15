"""
Stage many CSV files for review at once (e.g. a folder of thrust-stand logs).
Nothing is added to the catalog: review and approve each import on the "Add motor data" page.

Usage:
  python scripts/import_files.py logs/*.csv --manufacturer "T-Motor"
  python scripts/import_files.py stand_logs/ --manufacturer "Own bench" --prop 22x6.6 --cells 12
  python scripts/import_files.py file.csv --manufacturer X --model "MN5008 KV170" --mass-g 160 --dry-run

The motor model and prop can come from columns in the file; otherwise pass them here.
Files in one run share the details you pass, so group files by motor/prop when the file lacks them.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.data import load_catalog  # noqa: E402
from app.ingest import staging  # noqa: E402
from app.ingest.checks import check_batch  # noqa: E402
from app.ingest.csv_import import ImportProblem, parse_table  # noqa: E402

META_ARGS = ["manufacturer", "model", "kv", "mass_g", "max_current_a", "prop", "prop_diameter_in",
             "prop_pitch_in", "prop_mass_g", "cells", "voltage_v"]


def collect(paths: list[str]) -> list[Path]:
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in (".csv", ".tsv", ".txt"))
        elif p.exists():
            files.append(p)
        else:
            print(f"skip: {p} not found")
    return files


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="CSV files or folders")
    for name in META_ARGS:
        ap.add_argument(f"--{name.replace('_', '-')}", dest=name)
    ap.add_argument("--dry-run", action="store_true", help="read and check only, stage nothing")
    args = ap.parse_args()

    meta = {k: getattr(args, k) for k in META_ARGS if getattr(args, k) not in (None, "")}
    for k in ("kv", "mass_g", "max_current_a", "prop_diameter_in", "prop_pitch_in", "prop_mass_g", "voltage_v"):
        if k in meta:
            meta[k] = float(meta[k])
    if "cells" in meta:
        meta["cells"] = int(meta["cells"])

    catalog = load_catalog().motors
    staged = failed = 0
    for f in collect(args.paths):
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        try:
            r = parse_table(text, f.name, meta)
        except ImportProblem as e:
            failed += 1
            print(f"FAIL  {f.name}: {e}")
            continue
        issues = check_batch(r.motors, r.points, catalog)
        errors = sum(i["level"] == "error" for i in issues)
        warnings = len(issues) - errors
        setups = r.points.groupby(["motor_id", "prop", "cells"], dropna=False).ngroups
        summary = f"{len(r.motors)} motor(s), {setups} setup(s), {len(r.points)} steps; {errors} error(s), {warnings} to check"
        if args.dry_run:
            print(f"ok    {f.name}: {summary}")
        else:
            bid = staging.create_batch(r, f.read_bytes(), f.name, meta)
            staged += 1
            print(f"stage {f.name} -> {bid}: {summary}")
        for i in issues:
            if i["level"] == "error":
                print(f"        error: {i['motor_id']}{' ' + i['setup'] if i['setup'] else ''}: {i['message']}")

    if not args.dry_run:
        print(f"\n{staged} file(s) staged, {failed} failed. Review them at http://127.0.0.1:8000/import")


if __name__ == "__main__":
    main()
