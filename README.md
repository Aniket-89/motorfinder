# UAV Propulsion Selector

Internal tool for choosing motor + prop + cell-count combinations from measured
thrust-stand data. Tell it what the aircraft needs, either in plain English or
through the parameter form, and it ranks every tested setup, with a reason for
each rejection.

**Design rule: the LLM never picks parts or does arithmetic.** It only turns a
sentence into selection parameters. All numbers come from a deterministic engine
that interpolates the measured curves.

```
"10 kg quad, low amps, 2.5 kg per motor at 50%"
        │  LLM tool call (or keyword fallback)
        ▼
Requirements (app/schema.py) ──► engine (app/engine.py) ──► ranked setups + rejection reasons
                                      ▲
                     data/<source>/motors.csv + test_points.csv
```

## Run

```powershell
pip install -r requirements.txt
uvicorn app.main:app --reload          # http://127.0.0.1:8000
python -m pytest tests                 # engine, parser and data-repair tests
```

The LLM is optional and only reads requests. Without one, a keyword reader
handles requests, and the UI shows which reader ran.

To use OpenRouter, put your key in `.env` as `OPENROUTER_API_KEY` (see `.env.example`):
- The default is a free model with tool calling, plus a fallback model that is tried
  on rate limits or downtime.
- Free models allow 20 requests/minute and 50/day, or 1000/day after buying 10 credits.
- Only the typed sentence and the parameter definitions are sent. Motor data stays local.
- Some free providers may log prompts. Turn that off under OpenRouter's privacy
  settings if requests contain anything sensitive.

Compare models before settling on one:
```powershell
python scripts/eval_parser.py --rules                              # keyword-reader baseline (77%)
python scripts/eval_parser.py --model google/gemma-4-31b-it:free   # one model, 12 requests
```

## Questions you can ask

Type a sentence; the reader works out which question it is. The shortlist always updates, and the
other question types open a results panel above it with **Download Excel** / **CSV**.

| Question | Example |
|---|---|
| Find motors (default) | `10 kg quad, low amps, 12S, frame fits 24 inch props` |
| Look up named motors | `how does the U11 II do at 3000 m and 35 degrees on an 18 kg hexa` |
| Compare | `compare MN801S vs U11 II on a 20 kg octo` |
| Sweep altitude, temperature or weight | `show efficiency from 0 to 4000 m every 1000 m, quad 10 kg` |
| Max payload | `how much can this hexa lift at 2500 m` (say the weight is without motors to get payload) |

- **Motor names** are matched ignoring spaces and dashes ("U11 II" finds "U11II KV120"). A name matching
  several setups shows all of them; a name matching nothing lists the closest models.
- **Sweeps and max payload** use the motors you name, or the top 5 of the current shortlist.
- **Altitude** is the site elevation; give the actual air temperature too. "Density altitude 2500 m" is
  read as 2500 m at the ISA temperature (−1.25 °C).
- **Estimates are labelled.** Motor temperature in hot air is the bench temperature plus how much hotter
  the air is than the test stand (assumed 25 °C); thin-air cooling is not modelled.
- **Synthetic test motors are hidden by default.**
- Excel files include an **About** sheet with every input, the notes and which columns are estimates.

## Using it from Claude (Cowork or Claude Code) on another machine

Claude can drive the calculator directly, with no web server and no OpenRouter key. `cli.py` runs a
question and prints Markdown, and `CLAUDE.md` tells Claude how to use it and what never to do (no
calculating by hand, no extrapolating, no guessed motor names).

Make a bundle of only what's needed. It comes from git, so `.env` and its API key are never included:
```powershell
git archive -o uav_rag_cowork.zip HEAD app/__init__.py app/config.py app/data.py app/schema.py app/engine.py app/analysis.py app/export.py data cli.py CLAUDE.md requirements-core.txt tests/conftest.py tests/test_analysis.py tests/test_export.py tests/test_cli.py
```
On the other machine: unzip, then follow **Setup** in `CLAUDE.md` (Python 3.11+, a virtual
environment, `pip install -r requirements-core.txt`). Then ask Claude in that folder, e.g.
"compare the MN801S and U11 II on a 20 kg octo at 3000 m and save it as Excel".

The bundle carries the calculator's tests only (the web app, sentence reader and importer stay here).

## What the engine does

For each setup (one motor, one prop, one cell count, a throttle sweep):

1. Required hover thrust per motor = AUW / rotors, where AUW includes the propulsion mass in `dry` mode.
2. Coaxial pairs need `1/(1-coaxial_loss)` more isolated thrust. Altitude and temperature
   set the air density ratio σ, and the hover point is read from the sea-level table at `T/σ` with power × σ.
3. Interpolate throttle, current, power and rpm at that thrust. The engine does not
   extrapolate: thrust outside the tested range is rejected as "oversized" or "too small".
4. Check every enabled constraint: hover-throttle window, T/W, cells, hover, peak and total
   current, motor current rating, g/W, prop size, motor mass, temperature.
5. Rank by the chosen objective, or by a weighted score: each metric is normalized 0..1
   across the passing setups and multiplied by the weights you set in the UI.

## Parameters

Every field in `app/schema.py` appears in the UI automatically. A constraint whose
checkbox is unticked is off.

| Group | Parameters |
|---|---|
| Airframe | mass, AUW/dry mode, rotor count, coaxial + loss, ESC mass |
| Hover | target throttle %, min/max throttle %, min thrust/weight |
| Electrical | allowed cells, max hover A/motor, ESC limit A, max total hover A, respect motor rating, min g/W |
| Physical | prop diameter range, max motor mass, max temperature |
| Environment | altitude, ambient temperature |
| Endurance | battery mAh, chemistry (LiPo/Li-ion), usable fraction, avionics W → hover flight time with voltage sag (estimated battery constants), battery mass estimate |
| Ranking | objective (weighted, min current, max g/W, min power, max flight time, min mass, max T/W, closest throttle) + weights |

## Data

Each folder under `data/` is one source: `motors.csv` (one row per motor) and
`test_points.csv` (one row per throttle step). Add a folder, then click
**Reload data**. Problems the loader finds (missing mass, thrust that doesn't
increase with throttle, P ≠ V×I, too few points) are listed under the
**data issues** button.

| Folder | What it is |
|---|---|
| `data/tmotor/` | T-Motor's official UAV range (U, P, MN/Navigator, Antigravity), imported by `scripts/tmotor_import.py`: HTML tables parsed directly, test-report images transcribed and cross-checked (P = V×I, efficiency = thrust/power, monotonic sweeps). Misprinted source rows with impossible current/power are dropped; notes on each motor say what was kept or dropped. |
| `legacy/tmotor_legacy/` | Old hand-repaired U11 II / U13 II tables, kept out of the catalog (folders outside `data/` are not loaded). Superseded by the official pages in `data/tmotor/`; still used as a small fixed catalog by the tests and to calibrate `generate_synthetic.py`. |
| `data/synthetic/` | 14 `SYN-…` motors from `scripts/generate_synthetic.py`. A physics model calibrated against the real U11 II table (within about 10%). **Test data only, not real products.** Untick "Include synthetic" or delete the folder once real data is loaded. |

## Adding motor data

Don't copy and paste. Use **Add motor data** (`/import`): drop a CSV, check what was
read, then review and approve. Nothing reaches the selector until it is approved.

1. **Choose a file.** Thrust-stand logs and spreadsheet exports both work. Columns and
   units are read from the headers, e.g. `Thrust (kgf)`, `ESC signal (µs)`, `Current (mA)`,
   `Torque (N·m)`. Fill in only what the file doesn't contain, such as the manufacturer or
   the prop on a stand log.
2. **Check what was read.** The page shows the motors and setups found, what was
   adjusted, and every check. If a column was guessed wrong, change it there.
3. **Review and approve.** Fix values in place (the mini curves show dips), then add the
   import to a dataset. Approving merges into `data/<dataset>/`, keeps a copy of the
   original file in `data/<dataset>/sources/`, and records it in each motor's `source`.

What the importer handles automatically:
- Throttle given as %, as a 0–1 fraction, or as PWM µs (1000–2000 µs = 0–100%).
- Units: kg, kgf, N and lbf to g; mA to A; °F to °C.
- Many samples per throttle step (averaged) and idle rows (dropped).
- Several motors or props in one file (split into setups), with the cell count
  inferred from voltage.
- Spreadsheet autofill damage, e.g. "KV120, KV121…" down one motor's sweep.
  It is repaired and listed for review.

Checks block approval on errors: thrust that doesn't rise, under 3 steps, thrust that
looks like kg, current that looks like mA, unknown cells or prop size, a motor id that
already exists in another dataset. They also flag things to look at: missing mass or
current rating, power ≠ V×I, a KV that doesn't match the rpm, no full-throttle step,
and likely duplicates of catalog motors under a different spelling.

Many files at once (staged for review, never auto-approved):
```powershell
python scripts/import_files.py stand_logs/ --manufacturer "Own bench" --prop 22x6.6 --cells 12
python scripts/import_files.py exports/*.csv --manufacturer T-Motor --dry-run
```

## Layout

```
app/
  schema.py    Requirements: every selection parameter (also the LLM tool schema)
  data.py      load + validate data/*/ CSVs into setups (skips data/_inbox, data/_rejected)
  engine.py    interpolation, constraints, scoring
  agent.py     text -> Requirements (LLM tool call, regex fallback)
  ingest/      csv_import (columns, units, autofill repair), checks, staging (inbox, approve, reject)
  main.py      FastAPI: selection API + /api/import/preview, /api/imports/...
static/        selector page, import page, shared styles
scripts/       legacy repair, synthetic data, parser evaluation, bulk import
tests/         pytest suite (engine, parser, import pipeline)
legacy/        the original RAG prototype and its CSV, kept for reference
```
