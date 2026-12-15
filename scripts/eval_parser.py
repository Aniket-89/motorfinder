"""
Score how well a request reader turns plain English into Requirements.

Each case lists only the fields that MUST come out of the sentence; anything extra
the model sets is shown but not penalized.

Usage:
  python scripts/eval_parser.py --rules                 # built-in keyword reader, no API calls
  python scripts/eval_parser.py                         # model configured in .env (with fallbacks)
  python scripts/eval_parser.py --model google/gemma-4-31b-it:free   # one OpenRouter model, no fallbacks

Free OpenRouter models allow 20 requests/minute and 50/day (1000/day after buying 10 credits);
one run uses len(CASES) requests.
"""
import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import agent  # noqa: E402
from app.config import Config  # noqa: E402

CASES = [
    ("efficient motor with allof weight of 10kg for a quadcopter and when efficient might means low amp and the 2.5kg per motor be at 50%",
     {"mass_kg": 10, "rotor_count": 4, "hover_throttle_target": 50, "hover_throttle_min": 40, "hover_throttle_max": 60,
      "objective": "min_hover_current"}),
    ("hexa, 2kg per motor hovering at 45%, 12S, ESC 40A, frame fits 22 inch props",
     {"rotor_count": 6, "mass_kg": 12, "hover_throttle_target": 45, "cells_allowed": [12], "max_peak_current_a": 40,
      "max_prop_diameter_in": 22}),
    ("X8 heavy lift 25 kg AUW, longest flight time with 22000mah, altitude 2000 m",
     {"rotor_count": 8, "coaxial": True, "mass_kg": 25, "battery_capacity_mah": 22000, "altitude_m": 2000,
      "objective": "max_flight_time"}),
    ("lightweight 6S quad 1.8 kg, T/W 3",
     {"rotor_count": 4, "mass_kg": 1.8, "cells_allowed": [6], "min_thrust_to_weight": 3, "objective": "min_propulsion_mass"}),
    ("octocopter that weighs 14 kg without motors, needs at least 1.8 thrust to weight",
     {"rotor_count": 8, "mass_kg": 14, "mass_mode": "dry", "min_thrust_to_weight": 1.8}),
    ("quad for mapping, 6.5 kg total, max 15 A per motor at hover, best g/W",
     {"rotor_count": 4, "mass_kg": 6.5, "max_hover_current_a": 15, "objective": "max_hover_efficiency"}),
    ("we fly at 3500 m in hot weather around 30 degrees, quad 8kg, 12s",
     {"altitude_m": 3500, "ambient_temp_c": 30, "rotor_count": 4, "mass_kg": 8, "cells_allowed": [12]}),
    ("only real motors, no synthetic stuff, quad 10kg, motors under 400 g each",
     {"include_synthetic": False, "mass_kg": 10, "max_motor_mass_g": 400}),
    ("need a hexacopter of 18kg, motors must stay below 80 C, props between 20 and 26 inch",
     {"rotor_count": 6, "mass_kg": 18, "max_temp_c": 80, "min_prop_diameter_in": 20, "max_prop_diameter_in": 26}),
    ("y6 coax 9 kg, hover around 55 percent",
     {"rotor_count": 6, "coaxial": True, "mass_kg": 9, "hover_throttle_target": 55}),
    ("T-Motor only, quad 12kg, total battery current at hover under 80A",
     {"manufacturers": ["T-Motor"], "mass_kg": 12, "max_total_hover_current_a": 80}),
    ("Something that hovers at 3kg per motor on an octo",
     {"rotor_count": 8, "mass_kg": 24}),
    # question types (intent / motors / sweep_* are checked against the parsed question)
    ("how does the U11 II do at 3000 m on a 18 kg hexa",
     {"intent": "lookup", "motors": ["U11 II"], "altitude_m": 3000, "mass_kg": 18, "rotor_count": 6}),
    ("what does the MN801S draw on a 10 kg quad at 35 degrees",
     {"intent": "lookup", "motors": ["MN801S"], "ambient_temp_c": 35, "mass_kg": 10}),
    ("compare MN801S vs U11 II on a 20 kg octo",
     {"intent": "compare", "motors": ["MN801S", "U11 II"], "rotor_count": 8, "mass_kg": 20}),
    ("show efficiency from 0 to 4000 m every 1000 m, quad 10 kg",
     {"intent": "sweep", "sweep_variable": "altitude_m", "sweep_start": 0, "sweep_stop": 4000, "sweep_step": 1000}),
    ("compare U11 II and MN801S from 0 to 3000 m on a 15 kg hexa",
     {"intent": "sweep", "motors": ["U11 II", "MN801S"], "sweep_variable": "altitude_m", "mass_kg": 15}),
    ("hover throttle from 10 to 40 degrees for a 12 kg quad",
     {"intent": "sweep", "sweep_variable": "ambient_temp_c", "sweep_start": 10, "sweep_stop": 40}),
    ("how much can this hexa lift at 2500 m",
     {"intent": "max_payload", "rotor_count": 6, "altitude_m": 2500}),
    ("max payload for a 6 kg dry quad with MN801-S KV120",
     {"intent": "max_payload", "motors": ["MN801-S KV120"], "mass_kg": 6, "mass_mode": "dry"}),
    ("density altitude 2500 m, quad 8 kg, best efficiency",
     {"intent": "select", "altitude_m": 2500, "ambient_temp_c": -1.25, "objective": "max_hover_efficiency"}),
    ("10 kg quad, low amps",
     {"intent": "select", "mass_kg": 10, "objective": "min_hover_current"}),
]


def same(expected, got) -> bool:
    if isinstance(expected, bool) or isinstance(got, bool):
        return expected is got
    if isinstance(expected, (int, float)) and isinstance(got, (int, float)):
        return abs(expected - got) <= 1e-6 * max(1, abs(expected))
    if isinstance(expected, list) and isinstance(got, list):
        return sorted(str(x).lower() for x in expected) == sorted(str(x).lower() for x in got)
    return str(expected).lower() == str(got).lower()


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", action="store_true", help="score the keyword reader only")
    ap.add_argument("--model", help="OpenRouter model id to test alone (fallbacks disabled)")
    args = ap.parse_args()

    if args.rules:
        Config.LLM_PROVIDER = "none"
    elif args.model:
        Config.LLM_PROVIDER = "openrouter"
        Config.OPENROUTER_MODEL = args.model
        Config.OPENROUTER_FALLBACK_MODELS = []
    if not args.rules and Config.llm_settings() is None:
        sys.exit(f"No usable LLM for provider '{Config.LLM_PROVIDER}' - is the API key set in .env?")

    total = hit = fell_back = 0
    started = time.time()
    for i, (text, expected) in enumerate(CASES, 1):
        t0 = time.time()
        res = await agent.parse_request(text)
        q = res["question"]
        sweep = q.get("sweep") or {}
        got = {**res["requirements"], "intent": q["intent"], "motors": q["motors"],
               **{f"sweep_{k}": v for k, v in sweep.items() if k != "metrics"}}
        if not args.rules and res["parser"] == "rules":
            fell_back += 1
        misses = [f"{k}: want {v!r}, got {got.get(k)!r}" for k, v in expected.items() if not same(v, got.get(k))]
        total += len(expected)
        hit += len(expected) - len(misses)
        status = "ok  " if not misses else "MISS"
        print(f"[{status}] {i:2}. {text[:70]}  ({res['parser']}, {time.time() - t0:.1f}s)")
        for m in misses:
            print(f"         {m}")
        if res["parser"] == "rules" and res["assumptions"] and not args.rules:
            print(f"         {res['assumptions'][0]}")
        if not args.rules and i < len(CASES):
            await asyncio.sleep(3.2)   # stay under 20 requests/minute

    print(f"\nScore: {hit}/{total} expected fields ({100 * hit / total:.0f}%) in {time.time() - started:.0f}s"
          + (f"; {fell_back} request(s) fell back to the keyword reader" if fell_back else ""))


if __name__ == "__main__":
    asyncio.run(main())
