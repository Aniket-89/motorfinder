"""
FastAPI server for the UAV propulsion selector.

Run:  uvicorn app.main:app --reload      (binds to localhost by default)
"""
import re
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent import parse_request
from .analysis import run_question
from .export import to_csv, to_xlsx
from .config import Config
from .data import Catalog, load_catalog
from .engine import select
from .ingest import staging
from .ingest.checks import check_batch
from .ingest.csv_import import ImportProblem, parse_table
from .schema import Question, Requirements

state: dict = {}


def _load() -> Catalog:
    state["catalog"] = load_catalog()
    return state["catalog"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cat = _load()
    print(f"Loaded {len(cat.motors)} motors, {len(cat.setups)} setups, {len(cat.issues)} data issues")
    print(f"LLM: {Config.llm_info()}")
    yield


app = FastAPI(title="UAV Propulsion Selector", version="2.0.0", lifespan=lifespan)


class AskRequest(BaseModel):
    text: str
    base: dict | None = None   # current form values; parsed fields are layered on top


@app.get("/")
async def root():
    return FileResponse(Config.STATIC_DIR / "index.html")


@app.get("/api/schema")
async def schema():
    """Requirements JSON schema with defaults; the UI builds its form from this."""
    return Requirements.model_json_schema()


@app.post("/api/select")
async def run_select(req: Requirements):
    return select(state["catalog"], req)


@app.post("/api/ask")
async def ask(body: AskRequest):
    """Parse plain English into a question; always return the shortlist, plus the analysis it asked for."""
    if not body.text.strip():
        raise HTTPException(400, "text is empty")
    parsed = await parse_request(body.text)
    merged = {**(body.base or {}), **parsed["requirements"]}
    try:
        req = Requirements(**merged)
        q = Question(**parsed["question"], requirements=req)
    except Exception as e:
        raise HTTPException(422, f"invalid requirements: {e}")
    out = {**parsed, "applied": req.model_dump(), "intent": q.intent,
           "selection": select(state["catalog"], req), "analysis": None}
    if q.intent != "select":
        try:
            out["analysis"] = run_question(state["catalog"], q)
        except ValueError as e:
            out["error"] = str(e)
    return out


@app.post("/api/question")
async def question(q: Question):
    """Run a question (select, lookup, compare, sweep, max_payload) without any language parsing."""
    try:
        return run_question(state["catalog"], q)
    except ValueError as e:
        raise HTTPException(422, str(e))


class ExportTable(BaseModel):
    title: str
    columns: list[dict]
    rows: list[dict]
    notes: list[str] = []
    inputs: dict = {}


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.post("/api/export")
async def export(table: ExportTable, format: Literal["xlsx", "csv"] = "xlsx"):
    """Download a result table. CSV carries a UTF-8 byte-order mark so Excel shows °C correctly."""
    name = re.sub(r"[^A-Za-z0-9]+", "-", table.title).strip("-")[:60] or "results"
    data = table.model_dump()
    if format == "xlsx":
        content, media = to_xlsx(data), XLSX_TYPE
    else:
        content, media = ("\ufeff" + to_csv(data)).encode("utf-8"), "text/csv; charset=utf-8"
    return Response(content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'})


@app.get("/api/catalog")
async def catalog():
    cat = state["catalog"]
    motors = cat.motors.astype(object).where(cat.motors.notna(), None).to_dict("records")
    return {
        "motors": motors,
        "setups": [{"setup_id": s.setup_id, "motor_id": s.motor["motor_id"], "model": s.motor["model"],
                    "prop": s.prop, "cells": s.cells, "points": len(s.curve["thrust_g"]),
                    "synthetic": bool(s.motor["synthetic"])} for s in cat.setups],
        "issues": cat.issues,
    }


@app.get("/api/curve")
async def curve(setup_id: str):
    for s in state["catalog"].setups:
        if s.setup_id == setup_id:
            # untested values (e.g. no temperature reading) are NaN, which JSON can't carry: send null
            return {"setup_id": setup_id,
                    **{k: [None if x != x else x for x in v.tolist()] for k, v in s.curve.items()}}
    raise HTTPException(404, f"unknown setup {setup_id}")


@app.post("/api/reload")
async def reload():
    """Re-read data/ after editing CSVs, without restarting."""
    cat = _load()
    return {"motors": len(cat.motors), "setups": len(cat.setups), "issues": len(cat.issues)}


@app.get("/api/info")
async def info():
    cat = state["catalog"]
    return {"llm": Config.llm_info(), "motors": len(cat.motors), "setups": len(cat.setups),
            "synthetic_motors": int(cat.motors["synthetic"].sum()), "issues": len(cat.issues),
            "pending_imports": len(staging.list_batches())}


# ---------- import pipeline: preview -> stage -> review -> approve ----------

MAX_IMPORT_CHARS = 20_000_000


class ImportBody(BaseModel):
    filename: str
    content: str                       # file text, read in the browser
    meta: dict = {}                    # manufacturer, model, kv, mass_g, prop, cells ... for what the file lacks
    mapping: dict | None = None        # field -> column overrides chosen in the preview
    units: dict | None = None          # field -> unit overrides


class BatchEdit(BaseModel):
    motors: list[dict]
    points: list[dict]


class Approve(BaseModel):
    dataset: str


def _parse(body: ImportBody):
    if len(body.content) > MAX_IMPORT_CHARS:
        raise HTTPException(413, "File is too large (20 MB limit)")
    try:
        return parse_table(body.content, body.filename, body.meta, body.mapping, body.units)
    except ImportProblem as e:
        raise HTTPException(422, str(e))


@app.get("/import")
async def import_page():
    return FileResponse(Config.STATIC_DIR / "import.html")


@app.post("/api/import/preview")
async def import_preview(body: ImportBody):
    """Parse without saving: shows detected columns, units, sweeps and checks before anything is staged."""
    result = _parse(body)
    checks = check_batch(result.motors, result.points, state["catalog"].motors)
    to_records = lambda df: df.astype(object).where(df.notna(), None).to_dict("records")  # noqa: E731
    return {"mapping": result.mapping, "columns": result.columns, "unmapped": result.unmapped,
            "notes": result.notes, "repairs": result.repairs, "motors": to_records(result.motors),
            "points": to_records(result.points), "checks": checks}


@app.post("/api/imports")
async def import_create(body: ImportBody):
    result = _parse(body)
    batch_id = staging.create_batch(result, body.content.encode("utf-8"), body.filename, body.meta)
    return staging.load_batch(batch_id)


@app.get("/api/imports")
async def imports_list():
    return {"batches": staging.list_batches(), "datasets": _datasets()}


def _datasets() -> list[str]:
    return sorted(p.name for p in Config.DATA_DIR.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def _staging_call(fn, *args):
    try:
        return fn(*args)
    except staging.StagingError as e:
        raise HTTPException(400, str(e))


@app.get("/api/imports/{batch_id}")
async def import_get(batch_id: str, dataset: str | None = None):
    return _staging_call(staging.load_batch, batch_id, None, dataset)


@app.put("/api/imports/{batch_id}")
async def import_save(batch_id: str, body: BatchEdit):
    _staging_call(staging.save_batch, batch_id, body.motors, body.points)
    return staging.load_batch(batch_id)


@app.post("/api/imports/{batch_id}/approve")
async def import_approve(batch_id: str, body: Approve):
    result = _staging_call(staging.approve_batch, batch_id, body.dataset)
    cat = _load()
    return {**result, "catalog_motors": len(cat.motors), "catalog_setups": len(cat.setups)}


@app.post("/api/imports/{batch_id}/reject")
async def import_reject(batch_id: str):
    _staging_call(staging.reject_batch, batch_id)
    return {"rejected": batch_id}


app.mount("/static", StaticFiles(directory=Config.STATIC_DIR), name="static")
