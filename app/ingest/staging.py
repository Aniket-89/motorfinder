"""
Staging area for imports: data/_inbox/<batch id>/ holds batch.json, motors.csv,
test_points.csv and a copy of the original file. Nothing here reaches the selector
until it is approved, which merges it into data/<dataset>/ with its source recorded.
"""
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from ..config import Config
from ..data import MOTOR_COLUMNS, POINT_COLUMNS, load_catalog
from .checks import check_batch
from .csv_import import ImportResult, slugify

INBOX = "_inbox"
REJECTED = "_rejected"


class StagingError(ValueError):
    pass


def _root(data_dir: Path | None) -> Path:
    return Path(data_dir or Config.DATA_DIR)


def _batch_dir(batch_id: str, data_dir: Path | None) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", batch_id):
        raise StagingError("Invalid import id")
    d = _root(data_dir) / INBOX / batch_id
    if not d.is_dir():
        raise StagingError(f"No pending import '{batch_id}'")
    return d


def _catalog_motors(data_dir: Path | None) -> pd.DataFrame:
    try:
        return load_catalog(_root(data_dir)).motors
    except FileNotFoundError:
        return pd.DataFrame(columns=MOTOR_COLUMNS + ["dataset"])


def _records(df: pd.DataFrame) -> list[dict]:
    return df.astype(object).where(df.notna(), None).to_dict("records")


def create_batch(result: ImportResult, original: bytes, filename: str, meta: dict,
                 data_dir: Path | None = None) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    batch_id = f"{stamp}-{slugify(Path(filename).stem)[:40] or 'import'}"
    d = _root(data_dir) / INBOX / batch_id
    i = 1
    while d.exists():
        i += 1
        d = d.with_name(f"{batch_id}-{i}")
    batch_id = d.name
    d.mkdir(parents=True)

    suffix = Path(filename).suffix.lower() or ".csv"
    (d / f"source{suffix}").write_bytes(original)
    result.motors.to_csv(d / "motors.csv", index=False)
    result.points.to_csv(d / "test_points.csv", index=False)
    info = {
        "id": batch_id, "created": datetime.now().isoformat(timespec="seconds"), "status": "pending",
        "source_file": filename, "source_copy": f"source{suffix}", "meta": meta,
        "mapping": result.mapping, "unmapped": result.unmapped, "notes": result.notes, "repairs": result.repairs,
        "suggested_dataset": slugify(meta.get("manufacturer") or "imported").replace("-", "_"),
    }
    (d / "batch.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return batch_id


def _read(d: Path) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    info = json.loads((d / "batch.json").read_text(encoding="utf-8"))
    motors = pd.read_csv(d / "motors.csv")
    points = pd.read_csv(d / "test_points.csv")
    return info, motors, points


def load_batch(batch_id: str, data_dir: Path | None = None, target_dataset: str | None = None) -> dict:
    d = _batch_dir(batch_id, data_dir)
    info, motors, points = _read(d)
    checks = check_batch(motors, points, _catalog_motors(data_dir), target_dataset or info["suggested_dataset"])
    return {**info, "motors": _records(motors), "points": _records(points), "checks": checks}


def list_batches(data_dir: Path | None = None) -> list[dict]:
    inbox = _root(data_dir) / INBOX
    if not inbox.is_dir():
        return []
    catalog = _catalog_motors(data_dir)
    out = []
    for d in sorted((p for p in inbox.iterdir() if (p / "batch.json").exists()), reverse=True):
        info, motors, points = _read(d)
        checks = check_batch(motors, points, catalog, info["suggested_dataset"])
        out.append({
            "id": info["id"], "created": info["created"], "source_file": info["source_file"],
            "motors": len(motors), "setups": int(points.groupby(["motor_id", "prop", "cells"], dropna=False).ngroups),
            "points": len(points), "models": motors["model"].astype(str).tolist(),
            "errors": sum(c["level"] == "error" for c in checks),
            "warnings": sum(c["level"] == "warning" for c in checks),
        })
    return out


def save_batch(batch_id: str, motors: list[dict], points: list[dict], data_dir: Path | None = None) -> None:
    """Store edits made in review. A renamed motor id is carried over to its test points."""
    d = _batch_dir(batch_id, data_dir)
    m = pd.DataFrame(motors).reindex(columns=MOTOR_COLUMNS)
    p = pd.DataFrame(points).reindex(columns=POINT_COLUMNS)
    if m["motor_id"].isna().any():
        raise StagingError("Every motor needs an id")
    m["motor_id"] = m["motor_id"].map(slugify)
    p["motor_id"] = p["motor_id"].map(lambda x: slugify(x) if isinstance(x, str) else x)
    m.to_csv(d / "motors.csv", index=False)
    p.to_csv(d / "test_points.csv", index=False)


def approve_batch(batch_id: str, dataset: str, data_dir: Path | None = None) -> dict:
    """Merge into data/<dataset>/: motors are upserted by id, setups with the same prop+cells are replaced."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", dataset or ""):
        raise StagingError("Dataset name: lowercase letters, digits and underscores, e.g. tmotor or own_tests")
    root = _root(data_dir)
    d = _batch_dir(batch_id, data_dir)
    info, motors, points = _read(d)

    errors = [c for c in check_batch(motors, points, _catalog_motors(data_dir), dataset) if c["level"] == "error"]
    if errors:
        raise StagingError(f"{len(errors)} error(s) must be fixed first, e.g.: {errors[0]['message']}")

    target = root / dataset
    (target / "sources").mkdir(parents=True, exist_ok=True)
    source_name = f"{batch_id}{Path(info['source_copy']).suffix}"
    shutil.copy2(d / info["source_copy"], target / "sources" / source_name)
    origin = info["meta"].get("source_url") or info["source_file"]
    source_text = f"{origin} (imported {info['created'][:10]}, copy in {dataset}/sources/{source_name})"
    motors["source"] = source_text

    m_path, p_path = target / "motors.csv", target / "test_points.csv"
    old_m = pd.read_csv(m_path) if m_path.exists() else pd.DataFrame(columns=MOTOR_COLUMNS)
    old_p = pd.read_csv(p_path) if p_path.exists() else pd.DataFrame(columns=POINT_COLUMNS)

    # upsert motors: new non-empty values win, existing values fill gaps (e.g. a mass entered earlier)
    merged_m = motors.set_index("motor_id").combine_first(old_m.set_index("motor_id")).reset_index()
    incoming_setups = set(map(tuple, points[["motor_id", "prop", "cells"]].astype(str).values))
    keep = [tuple(r) not in incoming_setups for r in old_p[["motor_id", "prop", "cells"]].astype(str).values]
    merged_p = pd.concat([old_p[keep], points], ignore_index=True)

    merged_m.reindex(columns=MOTOR_COLUMNS).to_csv(m_path, index=False)
    merged_p.reindex(columns=POINT_COLUMNS).to_csv(p_path, index=False)
    shutil.rmtree(d)
    return {"dataset": dataset, "motors": len(motors), "points": len(points),
            "replaced_points": int((~pd.Series(keep, dtype=bool)).sum()) if len(keep) else 0}


def reject_batch(batch_id: str, data_dir: Path | None = None) -> None:
    """Move to data/_rejected/ rather than delete, so a mistaken reject can be recovered."""
    d = _batch_dir(batch_id, data_dir)
    dest = _root(data_dir) / REJECTED / batch_id
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(d), str(dest))
