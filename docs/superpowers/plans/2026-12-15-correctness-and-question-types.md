# Correctness Fixes and Question Types Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix four correctness risks in the propulsion selector and add lookup, compare, sweep and max-payload questions with Excel export.

**Architecture:** `evaluate_setup` in `app/engine.py` stays the single place that does physics. A new `app/analysis.py` builds the new question types on top of it and returns one common table shape; `app/export.py` turns that table into .xlsx/.csv. The language model fills one `Question` tool (intent + inputs); the keyword reader produces the same shape.

**Tech Stack:** Python 3.14, FastAPI, pydantic 2, pandas, numpy, openpyxl 3.1.5, pytest, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-15-correctness-and-question-types-design.md`

## Global Constraints
- The language model never picks parts or does arithmetic; every number comes from `evaluate_setup`.
- Never extrapolate beyond a tested curve: show "out of range" with the reason.
- Estimated values are labelled estimated in results and export (`"estimated": True` on the column).
- Ambiguous motor names return all matches with the list shown; no match is an error listing closest names.
- `include_synthetic` defaults to `False`.
- Sweep: variables `altitude_m`, `ambient_temp_c`, `mass_kg`; at most 25 values.
- Max payload tolerance 10 g.
- Default analysis set when no motors are named: top 5 of the current shortlist.
- `bench_ambient_c` default 25 °C.
- Pin `openpyxl==3.1.5`.
- Run tests with `python -m pytest tests -q` from the project root.

## Common table shape (used by Tasks 3–7)
```python
Table = {
  "title": str,
  "columns": [{"key": str, "label": str, "unit": str | None, "estimated": bool}],
  "rows": [dict],          # keys match columns[].key; a cell may be None or the string "out of range"
  "notes": [str],
  "inputs": dict,          # Requirements.model_dump() plus intent-specific inputs
}
```

## Review Focus
1. A sweep step where hover falls outside the curve for some setups but not others: that cell reads "out of range", other cells still filled. Test in Task 4.
2. A motor name that matches nothing in a compare with two names: the matched one still shows, the unmatched name is reported with closest names. Test in Task 3.
3. Max payload when the setup can't even lift its own propulsion at the given altitude: returns 0 kg with the binding limit, no crash or infinite loop. Test in Task 5.
4. Export of a table containing None and "out of range" cells: .xlsx writes blanks / text, not errors. Test in Task 6.
5. A sentence with both "compare" and a sweep range ("compare U11 and MN801 from 0 to 3000 m"): routes to `sweep` over the named motors. Test in Task 7.

---

### Task 0: Local git baseline

**Files:**
- Create: `.gitignore`

- [ ] **Step 1:** Write `.gitignore` with: `.env`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `data/_cache/`, `data/_inbox/`, `data/_rejected/`.
- [ ] **Step 2:** `git init`, then `git status` and confirm `.env` is not listed.
- [ ] **Step 3:** Run `python -m pytest tests -q`. Expected: `43 passed`.
- [ ] **Step 4:** Commit: `git add -A && git commit -m "chore: baseline before correctness and question-type work"`

### Task 1: Correctness fixes in schema and engine

**Files:**
- Modify: `app/schema.py`, `app/engine.py`, `static/app.js` (labels for the two new settings only)
- Test: `tests/test_engine.py`

**Interfaces:**
- Produces: `isa_temp_c(altitude_m: float) -> float` in `app/engine.py`; `Requirements.bench_ambient_c: float = 25.0`; `Requirements.prop_mass_g: Optional[float] = None`; result keys `est_max_temp_c` (float | None), `prop_mass_source` ("data" | "user" | "unknown"); `filter_setups(catalog, req) -> tuple[list[Setup], int]` (setups, excluded count), factored out of `select`.

- [ ] **Step 1: Write failing tests**
```python
def test_synthetic_hidden_by_default():
    assert Requirements().include_synthetic is False

def test_density_altitude_conversion_matches_isa():
    assert isa_temp_c(2000) == pytest.approx(2.0)
    assert air_density_ratio(2000, isa_temp_c(2000)) == pytest.approx(0.8216, abs=0.001)

def test_hot_air_raises_estimated_motor_temp():
    req = Requirements(mass_kg=12, rotor_count=4, ambient_temp_c=40, bench_ambient_c=25, max_temp_c=80)
    r = evaluate_setup(make_setup(), req, 1.0)          # fixture temp_c = 70
    assert r["est_max_temp_c"] == pytest.approx(85)
    assert any(x["code"] == "temperature" for x in r["reasons"])

def test_user_prop_mass_fills_gap_only():
    s = make_setup(); s.prop_mass_g = float("nan")
    r = evaluate_setup(s, Requirements(mass_kg=10, rotor_count=4, mass_mode="dry", prop_mass_g=50), 1.0)
    assert r["auw_kg"] == pytest.approx(10 + 4 * (200 + 50) / 1000)
    assert r["prop_mass_source"] == "user"
    r2 = evaluate_setup(make_setup(), Requirements(mass_kg=10, rotor_count=4, mass_mode="dry", prop_mass_g=50), 1.0)
    assert r2["prop_mass_source"] == "data"             # fixture has 40 g; user value not applied

def test_dry_mode_prop_note_is_single(catalog):
    res = select(catalog, Requirements(mass_kg=10, mass_mode="dry", include_rejected=True))
    assert sum("prop mass" in n for n in res["notes"]) == 1
    assert all("prop mass unknown" not in w for r in res["results"] for w in r["warnings"])
```
Also update `test_synthetic_filter` and any catalog test that expected synthetic rows to pass `include_synthetic=True` explicitly.

- [ ] **Step 2:** Run `python -m pytest tests/test_engine.py -q`. Expected: the five new tests FAIL.
- [ ] **Step 3: Implement**
  - `include_synthetic` default `False`.
  - `altitude_m` description: "Site elevation above sea level, m (pressure altitude). For a density altitude, set ambient_temp_c to the ISA temperature at that altitude."
  - `isa_temp_c(alt) = 15 - 6.5 * alt / 1000`.
  - `bench_ambient_c` (ge -20, le 50) and `prop_mass_g` (gt 0, optional) fields in the Environment and Airframe groups.
  - `est_max_temp_c = max_temp + (ambient_temp_c - bench_ambient_c)` when bench temp is known; the `max_temp_c` check uses it. Keep `max_temp_c` in results as the bench value.
  - Prop mass: use data when present; else `req.prop_mass_g` when given (`"user"`); else unknown. Drop the per-row "prop mass unknown" warning; `select` adds one note in dry mode: `"prop mass unknown for N setups: take-off weight is undercounted; set prop_mass_g if you know it"`.
  - In `select`, add a note when `altitude_m > 1500`: `"estimated motor temperature ignores weaker cooling in thin air"`.
  - Add labels/hints for the two new fields in `static/app.js` next to `ambient_temp_c`.
- [ ] **Step 4:** Run `python -m pytest tests -q`. Expected: all pass.
- [ ] **Step 5:** Commit `fix: hide synthetic by default, clarify altitude, estimate motor temp in hot air, prop mass note`.

### Task 2: Keyword reader reads temperature and density altitude

**Files:**
- Modify: `app/agent.py` (`parse_with_rules`)
- Test: `tests/test_engine.py` (existing rule-parser tests live here)

- [ ] **Step 1: Write failing tests**
```python
@pytest.mark.parametrize("text,temp", [("quad 8kg at 30 °C", 30), ("hot weather around 35 degrees", 35),
                                       ("ambient 40c, hexa", 40), ("-10 C winter ops", -10)])
def test_rules_read_temperature(text, temp):
    assert parse_with_rules(text)[0]["ambient_temp_c"] == temp

def test_rules_density_altitude():
    out, notes = parse_with_rules("density altitude 2000 m, quad 6 kg")
    assert out["altitude_m"] == 2000 and out["ambient_temp_c"] == pytest.approx(2.0)
    assert any("density altitude" in n for n in notes)
```
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Temperature regex: a number followed by `°c`, `c` (word boundary), `deg`, `degree(s)`, `celsius`. Must not match `12s`, `40a`, `22 inch`. "density altitude X m" sets both fields via `isa_temp_c` and adds a note; an explicit temperature in the same sentence wins. Add the same convention line to `SYSTEM_PROMPT`.
- [ ] **Step 4:** Run all tests; pass. Also run `python scripts/eval_parser.py --rules` and record the new score (was 77%).
- [ ] **Step 5:** Commit `feat(parser): read temperature and density altitude`.

### Task 3: Motor name resolver, lookup and compare

**Files:**
- Create: `app/analysis.py`, `tests/test_analysis.py`

**Interfaces:**
- Consumes: `evaluate_setup`, `air_density_ratio`, `filter_setups` (Task 1).
- Produces:
  - `resolve_setups(setups: list[Setup], names: list[str]) -> dict` → `{"matched": list[Setup], "by_name": {name: [setup_id]}, "unmatched": {name: [closest model names, up to 3]}}`
  - `lookup(catalog, req: Requirements, names: list[str]) -> dict` → `{"table": Table, "resolved": ..., "unmatched": ...}`
  - `compare(...)` same signature and shape; table adds `"best": {column_key: setup_id}`.
  - `METRIC_COLUMNS: list[dict]` (the column list shared by lookup/compare/sweep): hover throttle %, hover current A, hover power W, g/W, T/W, total hover current A, est. max temp °C (`estimated: True`), flight time min, passed, reasons.

- [ ] **Step 1: Write failing tests** (build setups in-test with `make_setup` copied into a `conftest.py`, models "U11 II KV120", "U11-II KV90", "MN801S KV120").
```python
def test_resolver_normalises_punctuation(): ...   # "u11 ii" matches both U11 II and U11-II
def test_resolver_kv_narrows(): ...               # "U11 II KV90" matches only that one
def test_resolver_unmatched_lists_closest(): ...  # "U12" -> unmatched with "U11 II KV120" among closest
def test_lookup_shows_failing_setup_with_reasons(): ...  # rows include passed=False and reasons text
def test_compare_partial_match_keeps_matched():   # Review Focus 2
    res = compare(cat, Requirements(mass_kg=12, rotor_count=4), ["MN801S", "XYZ999"])
    assert len(res["table"]["rows"]) == 1 and "XYZ999" in res["unmatched"]
def test_compare_marks_best(): ...                # lowest current / highest g/W flagged
```
- [ ] **Step 2:** Run; FAIL (module missing).
- [ ] **Step 3:** Implement. Normalise by lowercasing and removing everything but letters/digits per token; a setup matches a name when every token of the name appears in `model + prop` tokens. Closest names via `difflib.get_close_matches` on normalised model names. Lookup/compare ignore `include_synthetic`/manufacturer filters for named motors (the user asked for them) but add a note if a matched motor is synthetic.
- [ ] **Step 4:** Run; pass.
- [ ] **Step 5:** Commit `feat(analysis): resolve motor names, lookup and compare`.

### Task 4: Sweep

**Files:** Modify `app/analysis.py`; Test `tests/test_analysis.py`

**Interfaces:**
- Produces: `SweepSpec` (pydantic, in `app/schema.py`): `variable: Literal["altitude_m","ambient_temp_c","mass_kg"]`, `start: float`, `stop: float`, `step: float (gt 0)`, `metrics: list[str] = ["hover_throttle_pct","hover_efficiency_gw","thrust_to_weight"]`. `sweep(catalog, req, spec: SweepSpec, names: list[str] | None, top_n: int = 5) -> dict` with the common table: one row per setup, column key `f"{metric}@{value:g}"`, label e.g. `"g/W @ 3000 m"`.

- [ ] **Step 1: Write failing tests**
```python
def test_sweep_altitude_hand_calc():
    # fixture: 12 kg quad -> 3000 g/motor. sigma(3000 m, 15 C) = 0.6919
    res = sweep(cat, Requirements(mass_kg=12, rotor_count=4), SweepSpec(variable="altitude_m", start=0, stop=3000, step=3000), ["TEST"])
    row = res["table"]["rows"][0]
    assert row["hover_throttle_pct@0"] == pytest.approx(60, abs=0.1)
    assert row["hover_efficiency_gw@0"] == pytest.approx(8.57, abs=0.01)
    assert row["hover_throttle_pct@3000"] == pytest.approx(86.7, abs=0.1)
    assert row["hover_efficiency_gw@3000"] == pytest.approx(7.38, abs=0.02)

def test_sweep_out_of_range_cell():               # Review Focus 1
    # 18 kg quad at 0 m is in range (4500 g); at 3000 m needs 6504 g > 5000 g tested
    row = sweep(..., Requirements(mass_kg=18, rotor_count=4), SweepSpec(variable="altitude_m", start=0, stop=3000, step=3000), ["TEST"])["table"]["rows"][0]
    assert row["hover_throttle_pct@0"] == pytest.approx(90, abs=0.1)
    assert row["hover_throttle_pct@3000"] == "out of range"

def test_sweep_rejects_more_than_25_values():
    with pytest.raises(ValueError): sweep(..., SweepSpec(variable="altitude_m", start=0, stop=5000, step=100), ...)

def test_sweep_defaults_to_top_shortlist(catalog): ...  # names=None -> <= 5 rows, all from select()'s passed list
```
- [ ] **Step 2:** Run; FAIL.
- [ ] **Step 3:** Implement: values via `numpy.arange(start, stop + step/2, step)`; for each value copy `req` with that field, recompute σ, call `evaluate_setup`. A metric whose hover value is None gets `"out of range"`. Altitude labels in m, temperature in °C, mass in kg. Notes include σ for each altitude/temperature value. Est. temp columns carry `estimated: True`.
- [ ] **Step 4:** Run; pass.
- [ ] **Step 5:** Commit `feat(analysis): sweep altitude, temperature and mass`.

### Task 5: Max payload

**Files:** Modify `app/analysis.py`; Test `tests/test_analysis.py`

**Interfaces:**
- Produces: `max_payload(catalog, req, names: list[str] | None, top_n: int = 5) -> dict`; rows have `max_auw_kg`, `payload_kg` (float in dry mode, None in AUW mode), `limited_by` (reason code), `limit_detail` (message).

- [ ] **Step 1: Write failing tests**
```python
def test_max_payload_tw_binds():        # default min T/W 2.0, fixture max 5000 g x 4 = 20 kg -> 10 kg
    row = max_payload(cat, Requirements(rotor_count=4), ["TEST"])["table"]["rows"][0]
    assert row["max_auw_kg"] == pytest.approx(10.0, abs=0.01) and row["limited_by"] == "thrust_to_weight"

def test_max_payload_hover_throttle_binds():   # T/W off, hover max 60% -> 3000 g x 4 = 12 kg
    row = max_payload(cat, Requirements(rotor_count=4, min_thrust_to_weight=None, hover_throttle_max=60), ["TEST"])["table"]["rows"][0]
    assert row["max_auw_kg"] == pytest.approx(12.0, abs=0.01) and row["limited_by"] == "hover_throttle"

def test_max_payload_cannot_lift_itself():     # Review Focus 3
    # dry 12 kg at 3000 m: max AUW = 20 kg x 0.6919 / 2 = 6.92 kg < 12 kg + propulsion -> payload clamped to 0
    row = max_payload(cat, Requirements(rotor_count=4, mass_mode="dry", mass_kg=12, altitude_m=3000), ["TEST"])["table"]["rows"][0]
    assert row["max_auw_kg"] == pytest.approx(6.92, abs=0.02)
    assert row["payload_kg"] == 0 and "cannot lift" in row["limit_detail"]
```
- [ ] **Step 3:** Implement bisection on `mass_kg` (AUW mode) between 0 and `max_thrust_total / max(min_T/W, 1)` at σ, until bracket < 0.01 kg. "Passes" means no reason among the codes that worsen with weight: `thrust_to_weight, hover_throttle (max side only), hover_current, total_current, efficiency, temperature, above_range`. `below_range` and the hover-throttle *min* side are ignored. `limited_by` is the reason code that fails just above the result. In dry mode, `payload_kg = max_auw_kg − req.mass_kg − propulsion mass`, clamped at 0; when clamped, `limit_detail` starts with "cannot lift its own dry mass and propulsion"; otherwise None with a note "give the dry mass to get payload".
- [ ] **Steps 2, 4, 5:** run-fail, run-pass, commit `feat(analysis): max payload per setup with binding limit`.

### Task 6: Excel and CSV export

**Files:** Create `app/export.py`, `tests/test_export.py`; Modify `requirements.txt` (`openpyxl==3.1.5`)

**Interfaces:**
- Produces: `to_xlsx(table: Table) -> bytes`, `to_csv(table: Table) -> str`.

- [ ] **Step 1: Write failing tests**: xlsx round-trip via `openpyxl.load_workbook(BytesIO(...))` has sheets `"Results"` and `"About"`; header cells include unit (`"Hover current (A)"`) and `"(estimated)"` for estimated columns; None cell is blank and `"out of range"` stays text (Review Focus 4); About sheet lists every `inputs` key and every note. CSV first line equals the header labels.
- [ ] **Step 3:** Implement with openpyxl: bold header, freeze top row, column widths from header length.
- [ ] **Steps 2, 4, 5:** `pip install openpyxl==3.1.5`; run-fail, run-pass, commit `feat: export result tables to Excel and CSV`.

### Task 7: Question model and routing

**Files:** Modify `app/schema.py`, `app/agent.py`, `app/analysis.py`, `scripts/eval_parser.py`; Test `tests/test_agent_intents.py`

**Interfaces:**
- Produces: `Question` (pydantic): `intent: Literal["select","lookup","compare","sweep","max_payload"] = "select"`, `motors: list[str] = []`, `sweep: SweepSpec | None = None`, `top_n_for_analysis: int = 5 (1..20)`, `requirements: Requirements`. `run_question(catalog, q: Question) -> dict` → `{"intent", "selection"?: select() result, "table"?: Table, "unmatched"?: dict}`. `parse_request(text)` returns `{"requirements", "question": {intent, motors, sweep}, "assumptions", "parser"}`.

- [ ] **Step 1: Write failing tests** (rules reader):
```python
@pytest.mark.parametrize("text,intent,motors", [
    ("how does the U11 II do at 3000 m on a 18 kg hexa", "lookup", ["U11 II"]),
    ("compare MN801S vs U11 II on a 20 kg octo", "compare", ["MN801S", "U11 II"]),
    ("show efficiency from 0 to 4000 m every 1000 m, quad 10 kg", "sweep", []),
    ("how much can this hexa lift at 2500 m", "max_payload", []),
    ("10 kg quad, low amps", "select", []),
    ("compare U11 II and MN801S from 0 to 3000 m", "sweep", ["U11 II", "MN801S"]),   # Review Focus 5
])
def test_rules_intent(text, intent, motors): ...
def test_sweep_range_parsed(): ...   # start 0, stop 4000, step 1000, variable altitude_m; no step given -> 5 even steps
```
- [ ] **Step 3:** Implement:
  - Tool schema becomes `Question` fields flattened: the existing requirement fields plus `intent`, `motors`, `sweep_variable`, `sweep_start`, `sweep_stop`, `sweep_step`, `assumptions`. Keep `tool_choice` forced to one tool.
  - Prompt lines: "how does X do / what does X draw" → lookup; "compare / vs / versus" → compare; "from A to B" or "at different altitudes/temperatures" → sweep (named motors go in `motors`); "how much can it lift / max payload / max weight" → max_payload; otherwise select. Motor names copied as written, never invented.
  - Rules reader: same mapping with regexes; motor names = tokens matching `[A-Za-z]+[- ]?\d+[A-Za-z]*( (II|III|V2))?` excluding units, frame words and cell counts.
  - `run_question` dispatches to `select`/`lookup`/`compare`/`sweep`/`max_payload`.
  - `eval_parser.py`: add 10 cases covering the intents above; scoring compares `question.intent`, `question.motors` (order-insensitive) and the requirement fields.
- [ ] **Steps 2, 4, 5:** run-fail, run-pass (all tests), `python scripts/eval_parser.py --rules` and record score; commit `feat: route requests to lookup, compare, sweep and max payload`.

### Task 8: API and page

**Files:** Modify `app/main.py`, `static/index.html`, `static/app.js`, `static/styles.css`, `README.md`

**Interfaces:**
- Consumes: `run_question`, `to_xlsx`, `to_csv`, `parse_request`.
- Produces: `POST /api/question` (body `Question`) → `run_question` result; `POST /api/ask` → `{...parsed, "applied", "intent", ...run_question result}` (keeps `selection` for intent select so the current page still works); `POST /api/export?format=xlsx|csv` (body: Table) → file download with `Content-Disposition: attachment; filename="<title>.xlsx"`.

- [ ] **Step 1: Write failing tests** with `fastapi.testclient.TestClient`: `/api/question` sweep returns a table; `/api/export?format=xlsx` returns bytes starting with `PK` and the xlsx content type; `/api/ask` with "10 kg quad" still returns `selection`.
- [ ] **Step 3:** Implement endpoints. Page: a `#analysis` panel above the shortlist, hidden for intent select; renders title, notes, unmatched names with closest suggestions, the table (estimated columns marked with a small "est." tag), a **Download Excel** and **CSV** button; sweep also plots the first metric against the swept variable using the existing chart drawing code. README gains a "Questions you can ask" section with one example per intent.
- [ ] **Step 4:** Run all tests; then start `uvicorn app.main:app` and check in a browser: one sentence per intent renders, and the Excel file opens.
- [ ] **Step 5:** Commit `feat(ui): analysis panel and Excel download`.
