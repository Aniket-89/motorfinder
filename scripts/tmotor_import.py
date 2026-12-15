"""
Import T-Motor multirotor motors from uav-en.tmotor.com into the review inbox.

Product pages publish test data in two ways:
  * HTML tables (newer pages): parsed directly.
  * Images of the test report (older pages): transcribed into JSON files under
    data/_cache/tmotor/transcribed/, validated with `check`, then staged like the HTML ones.

Steps:
  python scripts/tmotor_import.py discover          # find product pages, cache them (1 request/second)
  python scripts/tmotor_import.py jobs              # list image-only pages that need transcribing
  python scripts/tmotor_import.py check [files]     # validate transcriptions row by row
  python scripts/tmotor_import.py stage [--approve] # stage every parsed/transcribed product for review

Nothing reaches the catalog until approved (in the UI, or with --approve for batches with zero errors).
"""
import argparse
import io
import json
import re
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Config  # noqa: E402
from app.ingest import staging  # noqa: E402
from app.ingest.checks import check_batch  # noqa: E402
from app.data import load_catalog  # noqa: E402
from app.ingest.csv_import import ImportProblem, parse_table  # noqa: E402

BASE = "https://uav-en.tmotor.com"
SERIES = ["u", "p", "Antigravity", "QAD", "navigato"]
CACHE = Config.DATA_DIR / "_cache" / "tmotor"
PAGES = CACHE / "pages"
TRANSCRIBED = CACHE / "transcribed"
INDEX = CACHE / "index.json"
DATASET = "tmotor"
USER_AGENT = "Mozilla/5.0 (internal propulsion catalog; 1 request/second)"
NOT_MOTOR = re.compile(r"\bprop\b|propeller|\besc\b|flame|alpha|adapter|\bqr\b|quick-release|^mf\d"
                       # "Without Pin" pages repeat the "Pin" motor's data (only the shaft differs)
                       r"|without pin", re.I)

STD_COLUMNS = ["model", "prop", "throttle_pct", "voltage_v", "thrust_g", "torque_nm", "current_a", "rpm",
               "power_w", "efficiency_gw", "temp_c"]
CSV_HEADERS = {"model": "Type", "prop": "Propeller", "throttle_pct": "Throttle (%)", "voltage_v": "Voltage (V)",
               "thrust_g": "Thrust (g)", "torque_nm": "Torque (N*m)", "current_a": "Current (A)", "rpm": "RPM",
               "power_w": "Power (W)", "temp_c": "Operating Temperature (°C)"}

_last_fetch = 0.0


def fetch(url: str) -> str:
    """GET with a 1 s gap between requests."""
    global _last_fetch
    wait = 1.0 - (time.time() - _last_fetch)
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=40) as r:
        body = r.read().decode("utf-8", errors="replace")
    _last_fetch = time.time()
    return body


def norm(s) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s))).strip()


def slug_of(url: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", url.split(".com/")[1].lower().replace(".html", "")).strip("-")


def first_number(s) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", norm(s).replace(",", ""))
    return float(m.group(0)) if m else None


# ---------------- discovery ----------------

def discover() -> dict:
    PAGES.mkdir(parents=True, exist_ok=True)
    index = json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}
    for series in SERIES:
        listing = fetch(f"{BASE}/Multirotor/Motors/{series}/")
        for url in sorted(set(re.findall(r'href="(https://uav-en\.tmotor\.com/20\d\d/[^"]+\.html)"', listing))):
            slug = slug_of(url)
            path = PAGES / f"{slug}.html"
            if not path.exists():
                path.write_text(fetch(url), encoding="utf-8")
            html = path.read_text(encoding="utf-8")
            title = norm(re.search(r"<title>([^<]*)", html).group(1)).split("|")[0].strip(" -")
            kind = "skip" if NOT_MOTOR.search(title) else ("html" if test_table(html) is not None else "image")
            index[slug] = {"url": url, "series": series, "title": title, "kind": kind,
                           "images": test_images(html) if kind == "image" else []}
            print(f"{kind:6} {series:12} {title}")
    INDEX.write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    return index


def test_images(html: str) -> list[str]:
    """Images in the test-data area (newer layout) or the specifications tab (older layout)."""
    box = re.search(r'class="testParameterBox">(.*?)</div>', html, re.S)
    if not box:
        box = re.search(r'id="b_news\d+"(.*?)</div>\s*</div>', html, re.S)
    return re.findall(r'src="(https://en\.tmotor\.com/uploadfile/[^"]+\.(?:jpg|jpeg|png))"', box.group(1)) if box else []


# ---------------- HTML pages ----------------

def _tables(html: str) -> list[pd.DataFrame]:
    try:
        return pd.read_html(io.StringIO(html), flavor="lxml")
    except ValueError:
        return []


def test_table(html: str) -> pd.DataFrame | None:
    for t in _tables(html):
        head = " ".join(norm(x) for x in t.iloc[0].tolist()).lower()
        if "thrust" in head and "throttle" in head:
            t = t.copy()
            t.columns = [norm(c) for c in t.iloc[0]]
            return t.iloc[1:].reset_index(drop=True)
    return None


def spec_tables(html: str) -> list[dict]:
    """Key/value spec tables (4 columns: k, v, k, v); keep those that name a KV."""
    specs = []
    for t in _tables(html):
        if t.shape[1] != 4:
            continue
        kv = {}
        for _, row in t.iterrows():
            for k, v in ((row.iloc[0], row.iloc[1]), (row.iloc[2], row.iloc[3])):
                if isinstance(k, str) and pd.notna(v):
                    kv[norm(k).lower()] = norm(v)
        kv_key = next((k for k in kv if re.match(r"^kv\b", k)), None)   # "KV" or "KV Value"
        if kv_key:
            kv["kv"] = kv[kv_key]
            specs.append(spec_from_pairs(kv))
    # the site sometimes labels two different spec tables with the same KV; don't guess which is which
    counts = pd.Series([s["kv"] for s in specs]).value_counts()
    for s in specs:
        if counts.get(s["kv"], 0) > 1:
            s["ambiguous"] = True
    return specs


def spec_from_pairs(kv: dict) -> dict:
    def find(*words, exclude=None):
        for k, v in kv.items():
            if all(w in k for w in words) and not (exclude and re.search(exclude, k)):
                return v
        return None
    cells = find("voltage") or find("cells") or find("lipo") or ""
    rng = re.search(r"(\d+)\s*(?:-|~|to)\s*(\d+)\s*S", cells, re.I)          # "6-12S", "3~8S"
    cell_nums = [int(rng.group(1)), int(rng.group(2))] if rng else [int(x) for x in re.findall(r"(\d+)\s*S", cells, re.I)]
    return {
        "kv": first_number(kv["kv"]),
        "mass_g": first_number(find("weight", exclude="package|excl") or find("weight", exclude="package") or ""),
        "max_current_a": first_number(find("peak current") or find("max", "current") or find("continuous current") or ""),
        "max_power_w": first_number(find("power", exclude="idle") or ""),
        "cells_min": min(cell_nums) if cell_nums else None,
        "cells_max": max(cell_nums) if cell_nums else None,
        "internal_resistance_mohm": first_number(find("resistance") or ""),
    }


def html_rows(html: str, title: str, specs: list[dict]) -> pd.DataFrame:
    t = test_table(html)
    # footnotes ("Note: ... @100% throttle running 10mins") span every column; real rows have a bare
    # number in both the throttle and the thrust cell
    numeric = r"^\s*\d+(?:\.\d+)?\s*%?\s*$"
    thr_col = next(c for c in t.columns if re.search("throttle", c, re.I))
    thrust_col = next(c for c in t.columns if re.search("thrust", c, re.I))
    t = t[t[thr_col].astype(str).str.match(numeric) & t[thrust_col].astype(str).str.match(numeric)]
    pick = {"model": r"^type|item", "prop": r"prop", "throttle_pct": r"throttle", "voltage_v": r"voltage",
            "thrust_g": r"thrust", "torque_nm": r"torque", "current_a": r"current", "rpm": r"rpm|speed",
            "power_w": r"power", "efficiency_gw": r"eff", "temp_c": r"temp"}
    out = pd.DataFrame()
    for std, pat in pick.items():
        col = next((c for c in t.columns if re.search(pat, c, re.I)), None)
        out[std] = t[col] if col is not None else np.nan
    out["model"] = out["model"].map(lambda s: re.sub(r"\s*-\s+(?=KV)", " ", norm(s)) if pd.notna(s) else s)  # "MN1010- KV135"
    if out["model"].isna().all():
        if len(specs) != 1:
            raise ImportProblem("test table has no motor column and the page lists several KVs")
        out["model"] = f"{title} KV{specs[0]['kv']:g}"
    for c in STD_COLUMNS[2:]:
        out[c] = out[c].map(lambda v: first_number(v) if pd.notna(v) else np.nan)
    return out


# ---------------- transcriptions ----------------

def check_transcription(data: dict) -> list[str]:
    """Row-level consistency checks for numbers read from images."""
    problems = []
    for key in ("url", "motors", "rows"):
        if key not in data:
            problems.append(f"missing '{key}'")
    if problems:
        return problems
    models = {m["model"] for m in data["motors"]}
    for m in data["motors"]:
        if m.get("kv") is None:
            problems.append(f"{m['model']}: kv missing")
    rows = pd.DataFrame(data["rows"])
    for c in ("model", "prop", "throttle_pct", "voltage_v", "current_a", "power_w", "thrust_g"):
        if c not in rows or rows[c].isna().any():
            problems.append(f"column '{c}' missing or has blanks")
    if problems:
        return problems
    # rows the transcriber re-read and confirmed are printed that way (the source itself is inconsistent)
    confirmed = rows.get("as_published", pd.Series(False, index=rows.index)).fillna(False).astype(bool)
    for i, r in rows.iterrows():
        tag = f"row {i} ({r['model']}, {r['prop']}, {r['throttle_pct']}%)"
        if r["model"] not in models:
            problems.append(f"{tag}: model not in motors list")
        if confirmed[i]:
            continue
        vi = r["voltage_v"] * r["current_a"]
        if abs(r["power_w"] - vi) / r["power_w"] > 0.03:
            problems.append(f"{tag}: power {r['power_w']} vs V×I {vi:.1f}")
        eff = r.get("efficiency_gw")
        if eff is not None and pd.notna(eff) and abs(eff - r["thrust_g"] / r["power_w"]) / eff > 0.03:
            problems.append(f"{tag}: efficiency {eff} vs thrust/power {r['thrust_g'] / r['power_w']:.2f}")
    for _, g in rows.groupby(sweep_ids(rows), sort=False):
        name = f"{g['model'].iat[0]} / {g['prop'].iat[0]} @ {g['voltage_v'].iat[0]} V"
        if len(g) < 3:
            problems.append(f"{name}: sweep of only {len(g)} row(s), check the throttle values")
        if g["voltage_v"].max() > 1.15 * g["voltage_v"].min():
            problems.append(f"{name}: voltage varies more than 15% inside one sweep")
        checked = g[~confirmed[g.index]]
        for c in ("thrust_g", "current_a", "rpm"):
            if c in checked and checked[c].notna().all() and not np.all(np.diff(checked[c].to_numpy(float)) > 0):
                problems.append(f"{name}: {c} does not increase row by row")
    return problems


def sweep_ids(rows: pd.DataFrame) -> pd.Series:
    """Number each throttle sweep: rows in printed order, same model + prop, throttle rising.

    Grouping by exact voltage fails both ways: some reports print a measured voltage per row
    (every row its own group), others test one prop at several pack voltages (one jumbled group).
    """
    new = ((rows["model"] != rows["model"].shift()) | (rows["prop"] != rows["prop"].shift())
           | (rows["throttle_pct"].diff() <= 0))
    return new.cumsum()


def broken_rows(rows: pd.DataFrame) -> pd.Series:
    """Rows kept 'as published' whose current or power is physically impossible.

    A wrong efficiency column is harmless (the engine recomputes it from thrust and power), but a
    decimal slip in current or power would bend the interpolated curves, so those rows are dropped.
    """
    confirmed = rows.get("as_published", pd.Series(False, index=rows.index)).fillna(False).astype(bool)
    bad = (rows["power_w"] - rows["voltage_v"] * rows["current_a"]).abs() / rows["power_w"] > 0.15
    for _, g in rows.groupby(sweep_ids(rows), sort=False):
        for c in ("current_a", "power_w", "thrust_g"):
            v = g[c].to_numpy(float)
            prev = np.r_[-np.inf, v[:-1]]
            nxt = np.r_[v[1:], np.inf]
            bad.loc[g.index] |= (prev < nxt) & ~((prev < v) & (v < nxt))
    return confirmed & bad


# ---------------- staging ----------------

def build_result(entry: dict, rows: pd.DataFrame, specs: list[dict], origin: str):
    rows = rows.dropna(subset=["thrust_g", "throttle_pct"])
    # the published efficiency column is redundant (thrust / power); a mismatch means the source disagrees with itself
    eff = rows["efficiency_gw"].astype(float)
    dev = ((rows["thrust_g"] / rows["power_w"]) / eff - 1).abs()
    flagged = rows[dev > 0.03]
    source_notes = []
    for (model, prop), g in flagged.groupby(["model", "prop"]):
        source_notes.append(f"{model} with {prop}: the published efficiency column disagrees with thrust ÷ power on "
                            f"{len(g)} row(s), by up to {dev[g.index].max():.0%}. Thrust and power kept as published; "
                            f"the selector computes efficiency from them.")
    csv_text =rows[[c for c in CSV_HEADERS]].rename(columns=CSV_HEADERS).to_csv(index=False)
    meta = {"manufacturer": "T-Motor", "source_url": entry["url"]}
    result = parse_table(csv_text, f"{slug_of(entry['url'])}.csv", meta, repair=False)
    for s in specs:
        if s.get("ambiguous"):
            result.notes.append(f"The page lists more than one spec table labelled KV{s['kv']:g}; "
                                f"mass and rating for the affected motors are left blank. Check the page and fill them in.")
            break
    by_kv = {s["kv"]: s for s in specs if s.get("kv") and not s.get("ambiguous")}
    for i, m in result.motors.iterrows():
        kv = first_number(re.search(r"kv\s*(\d+)", m["model"], re.I).group(1)) if re.search(r"kv\s*\d+", m["model"], re.I) else None
        spec = by_kv.get(kv) or (specs[0] if len(specs) == 1 and not specs[0].get("ambiguous") else None)
        if not spec:
            result.notes.append(f"No spec table matched {m['model']}: mass and rating left blank")
            continue
        for col in ("mass_g", "max_current_a", "max_power_w", "cells_min", "cells_max"):
            if spec.get(col) is not None:
                result.motors.at[i, col] = spec[col]
        if spec.get("kv"):
            result.motors.at[i, "kv"] = spec["kv"]
        if spec.get("internal_resistance_mohm"):
            result.motors.at[i, "notes"] = f"internal resistance {spec['internal_resistance_mohm']:g} mΩ"
    series = entry["series"].replace("navigato", "Navigator")
    result.notes.insert(0, f"T-Motor {series} series, {origin}: {entry['url']}")
    result.notes += source_notes
    for note in source_notes:   # keep it with the motor too, so it survives approval
        mid = result.motors["model"] == note.split(" with ")[0]
        result.motors.loc[mid, "notes"] = (result.motors.loc[mid, "notes"].fillna("").astype(str) + " " + note).str.strip()
    return result


def already_handled(url: str, catalog_motors: pd.DataFrame) -> bool:
    inbox = Config.DATA_DIR / staging.INBOX
    for bj in inbox.glob("*/batch.json") if inbox.exists() else []:
        if json.loads(bj.read_text(encoding="utf-8"))["meta"].get("source_url") == url:
            return True
    return catalog_motors["source"].astype(str).str.startswith(url + " ").any()


def stage_all(approve: bool, force: bool) -> None:
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    catalog = load_catalog().motors
    staged = skipped = waiting = failed = approved = 0
    for slug, entry in index.items():
        if entry["kind"] == "skip":
            continue
        if not force and already_handled(entry["url"], catalog):
            skipped += 1
            continue
        try:
            if entry["kind"] == "html":
                html = (PAGES / f"{slug}.html").read_text(encoding="utf-8")
                specs = spec_tables(html)
                rows = html_rows(html, entry["title"], specs)
                origin, original = "parsed from the page's HTML tables", html.encode("utf-8")
            else:
                tf = TRANSCRIBED / f"{slug}.json"
                if not tf.exists():
                    waiting += 1
                    continue
                data = json.loads(tf.read_text(encoding="utf-8"))
                problems = check_transcription(data)
                if problems:
                    failed += 1
                    print(f"HOLD  {entry['title']}: transcription has {len(problems)} problem(s), e.g. {problems[0]}")
                    continue
                specs = data["motors"]
                raw = pd.DataFrame(data["rows"])
                dropped = broken_rows(raw)
                rows = raw[~dropped].reindex(columns=STD_COLUMNS)
                origin = "transcribed from test-report images " + ", ".join(data.get("images_used", []))
                if dropped.any():
                    origin += "; dropped as misprinted in the source: " + ", ".join(
                        f"{r.model} {r.prop} {r.throttle_pct:g}%" for r in raw[dropped].itertuples())
                if "as_published" in raw and raw["as_published"].fillna(False).astype(bool).any():
                    n = int(raw["as_published"].fillna(False).astype(bool).sum())
                    origin += (f"; {n} row(s) are inconsistent in the source image itself and were kept as printed"
                               + (f" ({data['source_issues']})" if data.get("source_issues") else ""))
                original = tf.read_bytes()
            result = build_result(entry, rows, specs, origin)
        except (ImportProblem, KeyError, ValueError, AttributeError) as e:
            failed += 1
            print(f"FAIL  {entry['title']}: {e}")
            continue
        bid = staging.create_batch(result, original, f"tmotor-{slug}.{'html' if entry['kind'] == 'html' else 'json'}",
                                   {"manufacturer": "T-Motor", "source_url": entry["url"]})
        staged += 1
        issues = check_batch(result.motors, result.points, catalog, DATASET)
        errors = [i for i in issues if i["level"] == "error"]
        status = f"{len(result.motors)} motor(s), {len(result.points)} steps, {len(errors)} error(s)"
        if approve and not errors:
            staging.approve_batch(bid, DATASET)
            approved += 1
            catalog = load_catalog().motors
            status += ", approved"
        print(f"stage {entry['title']}: {status}")
        for e in errors[:3]:
            print(f"        error: {e['motor_id']} {e['setup'] or ''}: {e['message']}")
    print(f"\nstaged {staged} (approved {approved}), already handled {skipped}, awaiting transcription {waiting}, "
          f"failed/held {failed}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover")
    sub.add_parser("jobs")
    c = sub.add_parser("check")
    c.add_argument("files", nargs="*")
    s = sub.add_parser("stage")
    s.add_argument("--approve", action="store_true", help="approve batches that have no errors")
    s.add_argument("--force", action="store_true", help="stage again even if already staged or approved")
    args = ap.parse_args()

    if args.cmd == "discover":
        discover()
    elif args.cmd == "jobs":
        index = json.loads(INDEX.read_text(encoding="utf-8"))
        jobs = [{"slug": k, **v} for k, v in index.items() if v["kind"] == "image" and not (TRANSCRIBED / f"{k}.json").exists()]
        (CACHE / "image_jobs.json").write_text(json.dumps(jobs, indent=1, ensure_ascii=False), encoding="utf-8")
        for j in jobs:
            print(f"{j['slug']:32} {j['title']:30} {len(j['images'])} image(s)")
        print(f"{len(jobs)} page(s) to transcribe -> {CACHE / 'image_jobs.json'}")
    elif args.cmd == "check":
        files = [Path(f) for f in args.files] or sorted(TRANSCRIBED.glob("*.json"))
        bad = 0
        for f in files:
            problems = check_transcription(json.loads(f.read_text(encoding="utf-8")))
            bad += bool(problems)
            print(f"{'OK  ' if not problems else 'FAIL'} {f.name}" + "".join(f"\n      {p}" for p in problems[:15]))
        sys.exit(1 if bad else 0)
    elif args.cmd == "stage":
        stage_all(args.approve, args.force)


if __name__ == "__main__":
    main()
