# Propulsion calculator: instructions for Claude

This folder holds measured thrust-stand data for drone motors and a deterministic calculator.
Use it to answer motor and propeller questions: shortlisting, lookups, comparisons, altitude and
temperature effects, and max payload.

## Rules (do not break these)

1. **Never calculate propulsion numbers yourself.** Every throttle, current, power, g/W, thrust-to-weight,
   temperature, flight time and payload figure comes from `python cli.py ask`. Don't interpolate
   curves, apply density corrections or estimate values in your head or in your own code, even
   "roughly". If the tool can't answer, say so and say what's missing.
2. **Never extrapolate.** "out of range" means the hover point is outside the tested curve. Report it
   as that (e.g. "oversized for this weight" or "too small"), not as a number.
3. **Say which values are estimates.** Columns marked "(estimated)" are estimates; say so in the
   answer. Today that's motor temperature in hot air.
4. **Never guess a motor name.** Check names with `python cli.py motors --search "<name>"`. If a name
   matches several setups, show them all or ask which one. If it matches nothing, show the closest
   names and ask.
5. **Synthetic motors are test data**, not products. They're excluded by default; never recommend one.
6. **State your assumptions**, such as "assumed all-up weight", "assumed 15 °C", "rotor count from
   'hexa'", so the user can correct them.

## Setup (once per machine)

```bash
python3 --version          # needs 3.11 or newer (pandas 3). On a Mac: brew install python@3.12
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements-core.txt
python cli.py motors --search "U11 II"    # quick check
```

Always run commands from this folder with the virtual environment active.

## Workflow

1. Turn the request into a question (see `python cli.py schema` for every field). Pick the intent:

   | The user wants | intent | needs |
   |---|---|---|
   | motors for a drone | `select` | requirements |
   | how named motors do at some conditions | `lookup` | `motors` |
   | named motors side by side | `compare` | `motors` |
   | a value across altitude, temperature or weight | `sweep` | `sweep` (+ optional `motors`) |
   | how much a design can lift | `max_payload` | optional `motors` |

   Without `motors`, sweep and max_payload use the top 5 of the shortlist for those requirements.
2. Check motor names with `motors --search` before lookup or compare.
3. Run `python cli.py ask --json '<question>'`. Add `--xlsx <file>.xlsx` when the user wants a
   spreadsheet (also `--csv`). For a long question, write it to a .json file and use `--file`.
4. Answer from the output: the recommendation or key numbers first, then why, then the notes and
   assumptions. Keep the tool's units. If you saved a file, give its path.

Exit code 2 with "Invalid question" or "Can't answer" means the question was wrong or impossible
(e.g. a sweep value outside the allowed range): fix it or tell the user. Exit code 1 from
`motors --search` means no match.

## Reading requests

- quad = 4 rotors, hexa = 6, octo = 8, X8 = 8 coaxial (`coaxial: true`), Y6 = 6 coaxial.
- "N kg per motor" means hover thrust per motor: `mass_kg = N × rotor_count`.
- "weighs X without motors" means `mass_mode: "dry"`. Max payload needs dry mode to report payload.
- "hover at 50%" means `hover_throttle_target: 50`, `hover_throttle_min: 40`, `hover_throttle_max: 60`.
- "12S" means `cells_allowed: [12]`. "ESC 40 A" means `max_peak_current_a: 40`. "Frame fits 22 inch"
  means `max_prop_diameter_in: 22`.
- `altitude_m` is the site elevation. Also set `ambient_temp_c` when the user gives a temperature.
  For a **density altitude** D, set `altitude_m: D` and `ambient_temp_c: 15 - 6.5 × D / 1000`.
- "Motors must stay below 80 °C" is `max_temp_c: 80`, the motor limit, not the air temperature.
  "25C" next to mAh or LiPo is a battery C-rating; ignore it.
- "Low amps" means `objective: "min_hover_current"`. "Efficient" means `"max_hover_efficiency"`.
  "Endurance" means `"max_flight_time"` (needs `battery_capacity_mah`). "Light" means
  `"min_propulsion_mass"`.
- Battery chemistry: `battery_chemistry: "liion"` for Li-ion packs (default `lipo`).
- Prop masses are missing from the T-Motor data. In dry mode the tool says so. Ask for the prop mass
  (`prop_mass_g`) when payload matters.

## Examples

```bash
python cli.py ask --json '{"requirements": {"mass_kg": 10, "rotor_count": 4, "cells_allowed": [12], "objective": "min_hover_current"}}'

python cli.py ask --json '{"intent": "lookup", "motors": ["U11 II"], "requirements": {"mass_kg": 18, "rotor_count": 6, "altitude_m": 3000, "ambient_temp_c": 35}}'

python cli.py ask --json '{"intent": "compare", "motors": ["MN801S", "U11 II"], "requirements": {"mass_kg": 20, "rotor_count": 8}}'

python cli.py ask --xlsx efficiency_vs_altitude.xlsx --json '{"intent": "sweep", "sweep": {"variable": "altitude_m", "start": 0, "stop": 4000, "step": 1000, "metrics": ["hover_efficiency_gw", "hover_throttle_pct"]}, "requirements": {"mass_kg": 10, "rotor_count": 4}}'

python cli.py ask --json '{"intent": "max_payload", "requirements": {"mass_kg": 8, "mass_mode": "dry", "rotor_count": 6, "altitude_m": 2500}}'
```

Sweep metrics: `hover_throttle_pct`, `hover_current_a`, `hover_power_w`, `hover_efficiency_gw`,
`thrust_to_weight`, `total_hover_current_a`, `est_max_temp_c`, `flight_time_min`. At most 25 values.

## What the calculator does not model yet

Thrust-to-weight on a nearly empty battery, motor-out, wind margin, forward flight, changing
payload (tank emptying). Flight time is hover only (voltage sag modelled with estimated battery
constants: generic LiPo or Li-ion voltage curve, default pack resistance, 3.5 V/3.0 V cutoff per cell).
The battery's own weight is not added to `mass_kg`: the tool estimates it (`battery_mass_est_kg`) and
warns when it looks too heavy for the take-off weight. Say this when it matters to the question.
Don't fill the gap with your own estimate.

## Adding motor data

Each folder under `data/` is one source with `motors.csv` (one row per motor) and
`test_points.csv` (one row per throttle step). The column lists are in `app/data.py`. To add a
thrust-stand log, convert it to those two files in a new folder, e.g. `data/own_bench/`. Then run
`python cli.py motors --search "<new motor>"` to check that it loads. The loader skips setups with
fewer than 3 points or thrust that doesn't rise with throttle. Never invent missing values: leave
them blank.

## Tests

`pip install pytest` then `python -m pytest tests -q`. Run them after changing anything in `app/`.
