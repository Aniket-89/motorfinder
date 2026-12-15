# Correctness fixes and new question types (steps 1 and 2)

Date: 2026-12-15. Status: draft for approval.

## Why
The selector answers one question: "find me a motor for this drone". The team also asks how a given motor
performs in given conditions, how several setups compare, how performance changes with altitude or heat,
and how much a design can lift. The user wants the answers as tables they can open in Excel, with values
such as "g/W at 3000 m" as columns.

The existing rule stays: **the language model never picks parts or does arithmetic.** It only chooses
which calculation to run and fills in its inputs. Every number comes from the deterministic engine reading
the measured curves.

## Goals
1. Fix four correctness risks (step 1).
2. Add four question types: lookup, compare, sweep, max payload (step 2).
3. Export any result table to Excel (.xlsx) and CSV.
4. Let both the language model and the keyword reader route a sentence to the right question type.

## Non-goals (later steps)
- Battery model: voltage sag, Li-ion, empty-pack T/W, battery mass trade, "what battery gives 25 min" (step 3).
- Margins: motor-out, wind, full vs empty tank (step 4).
- Extrapolating beyond tested curves, and humidity (under 2% effect).

## Anti-goals
- A number the model wrote rather than the engine.
- An estimate shown without saying it is an estimate.
- Silently matching the wrong motor when a name is ambiguous.

## Approaches considered
| Approach | Trade-off | Verdict |
|---|---|---|
| **A. One tool with an `intent` field** (`select`, `lookup`, `compare`, `sweep`, `max_payload`) plus a few new fields | One forced tool call, which small free models handle well; the schema grows a little | **Chosen** |
| B. One tool per question type, model picks | Cleaner per tool, but free/local models pick the wrong tool or none more often | Rejected |
| C. Free chat agent that calls the engine in a loop | Most flexible, but more requests (50/day free limit) and harder to keep from doing arithmetic itself | Rejected |

## Step 1: correctness fixes
1. **Synthetic motors off by default.** `include_synthetic` default becomes `False`. The UI label stays;
   tests that relied on the default set it explicitly.
2. **Altitude meaning.** `altitude_m` is the site elevation (pressure altitude), with `ambient_temp_c`
   the actual air temperature. The description is corrected. If a request says "density altitude X",
   the parser sets `altitude_m = X` and `ambient_temp_c` to the ISA temperature at X (15 − 6.5·X/1000 °C),
   and states this assumption. This prevents counting the temperature twice.
3. **Hot air raises motor temperature (estimate).** New `bench_ambient_c` setting (default 25 °C, *my call*,
   since T-Motor doesn't state test ambient). Estimated hover/max temperature = bench temperature +
   (ambient − bench ambient). Altitude cooling loss is **not** modelled; a note says so when altitude > 1500 m.
   The value is labelled "estimated" in results and export, and `max_temp_c` checks use it.
4. **Missing propeller mass.** In `dry` mode a single top-level note says prop mass is unknown for N setups
   and the weight is undercounted, instead of a warning on every row. New optional `prop_mass_g` setting
   fills the gap when the user knows it (applied only where data is missing, marked as user-supplied).
5. **Keyword reader:** reads temperatures ("30 °C", "30 degrees", "hot weather around 30") and
   "density altitude".

## Step 2: question types
All types reuse `evaluate_setup`, so constraints, density and coaxial logic stay in one place.

| Intent | Example | Output |
|---|---|---|
| `select` | (existing) | ranked shortlist |
| `lookup` | "How does the U11 II with 30" prop do at 3000 m, 35 °C, 18 kg hexa?" | one row per matching setup, with pass/fail reasons shown, not filtered out |
| `compare` | "Compare MN801S and U11 II on a 20 kg octo" | same rows side by side, best value per metric highlighted |
| `sweep` | "Show g/W for the shortlist from 0 to 4000 m" | table: one row per setup, columns per value (e.g. `g/W @ 3000 m`) |
| `max_payload` | "How much can this hexa lift at 2500 m?" | largest AUW per setup that still passes every enabled limit, and which limit stops it |

Details:
- **Motor names to setups.** A name resolver matches words in the request against model names and props
  (case and punctuation ignored, "U11 II" = "U11-II"). One match is used. Several matches are all
  returned for lookup/compare, with the list shown. No match is an error listing the closest names. Never guessed.
- **Which setups a sweep or max-payload uses.** Named motors if given; otherwise the top N of the current
  shortlist (default 5).
- **Sweep variables:** `altitude_m`, `ambient_temp_c`, `mass_kg`. Range given as from/to/step, max 25 values.
  Metrics in the table: hover throttle, hover current, hover power, g/W, T/W, estimated temp, flight time if
  a battery is set. A value outside the tested curve is shown as "out of range" with the reason, never extrapolated.
- **Max payload:** bisection on AUW between 0 and the T/W-limited mass, checking only limits that get
  worse as weight rises (T/W, max hover throttle, hover/total current, max temperature, g/W). Reports AUW and
  AUW minus the stated dry mass when known. Tolerance 10 g.
- **Schema:** `Requirements` stays the selection settings. A new `Question` model wraps it:
  `intent`, `motors: list[str]`, `sweep: {variable, start, stop, step}`, `top_n_for_analysis`.
  This is the tool schema the model fills.
- **API:** `POST /api/ask` returns `intent` and the matching result. New `POST /api/question` runs a
  `Question` directly (used by the form). `POST /api/export?format=xlsx|csv` returns any result table.
  Excel files carry a second sheet "About" with the inputs, air density ratio, data sources, and which
  columns are estimated.
- **UI:** the existing page keeps the shortlist. A result area above it renders lookup/compare/sweep/max-payload
  as a table with a **Download Excel** button; sweep also draws a line chart with the existing chart code.
- **Dependency:** `openpyxl` (pinned) for .xlsx.

## Tests (written first)
- Density: ISA 3000 m = 0.742 (exists); density-altitude conversion gives the same σ as the ISA input.
- Temperature estimate: bench 70 °C, ambient 40, bench ambient 25 → 85 °C; triggers `max_temp_c`.
- Synthetic default excludes `SYN-` motors.
- Name resolver: exact, punctuation variants, ambiguous, no match.
- Sweep on the fixture curve: hand-calculated throttle and g/W at 0/1500/3000 m; out-of-range cell.
- Max payload on the fixture: hand-calculated limit from T/W and from max hover throttle; reports the binding limit.
- Export: .xlsx opens, has both sheets, column headers include units and conditions.
- Parser: 10 new sentences in `scripts/eval_parser.py` and rules unit tests covering each intent.

## Left to the builder
Exact UI layout of the result area, column ordering, wording of notes.

## Housekeeping (my call)
The project isn't in git. Before changing code I'll run `git init` and commit the current state locally
(no remote, nothing pushed), so every change can be reviewed and undone.
