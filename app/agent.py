"""
Natural language -> Requirements.

The LLM never picks motors or does arithmetic. It only fills the selection
parameters through a tool call; the engine does the rest. If no LLM is
configured or the call fails, a keyword/regex parser covers the common phrasings.
"""
import json
import re

from pydantic import ValidationError

from .config import Config
from .engine import isa_temp_c
from .schema import Requirements

# Parameters the UI controls directly; keeping them out keeps the tool schema small for local models
_HIDDEN_FROM_LLM = {"weights", "top_n", "include_rejected"}

SYSTEM_PROMPT = """You convert a drone engineer's request into motor-selection parameters.
Call set_requirements exactly once. Only set parameters the user stated or clearly implied; leave the rest out.

Conventions:
- quad/quadcopter=4 rotors, hexa=6, octo=8. X8 = 8 rotors coaxial, Y6 = 6 rotors coaxial.
- "N kg per motor" means hover thrust per motor: mass_kg = N * rotor_count (unless a total mass is also given).
- "hover at 50%" or "2.5 kg per motor at 50%" -> hover_throttle_target=50, hover_throttle_min=40, hover_throttle_max=60
  (a stated hover throttle is a requirement; use a +/-10% window unless the user gives one).
- "low amp"/"low current" -> objective=min_hover_current. "efficient" -> objective=max_hover_efficiency.
  "long flight"/"endurance" -> objective=max_flight_time. "light"/"lightweight" -> objective=min_propulsion_mass.
  Several goals or unclear -> objective=weighted.
- "12S" -> cells_allowed=[12]. "ESC 40A" -> max_peak_current_a=40. "frame fits 22 inch props" -> max_prop_diameter_in=22.
- "weighs 6 kg without motors" -> mass_mode="dry".
- "30 degrees", "30 °C", "hot weather around 30" -> ambient_temp_c=30. altitude_m is the site elevation.
- "density altitude X m" -> altitude_m=X and ambient_temp_c = 15 - 6.5*X/1000 (ISA), unless a temperature is also stated.
List every interpretation you made in `assumptions`."""


def _tool_schema() -> dict:
    schema = Requirements.model_json_schema()
    props = {}
    for name, spec in schema["properties"].items():
        if name in _HIDDEN_FROM_LLM:
            continue
        spec = dict(spec)
        # Optional[X] -> X: small local models handle plain types far better than anyOf/null
        if "anyOf" in spec:
            non_null = [s for s in spec.pop("anyOf") if s.get("type") != "null"]
            spec.update(non_null[0])
        spec.pop("default", None)
        spec.pop("title", None)
        props[name] = spec
    props["assumptions"] = {"type": "array", "items": {"type": "string"},
                            "description": "Interpretations you made, one short sentence each"}
    return {
        "type": "function",
        "function": {
            "name": "set_requirements",
            "description": "Set the motor selection parameters extracted from the request",
            "parameters": {"type": "object", "properties": props},
        },
    }


def _validated(fields: dict, notes: list[str]) -> dict:
    """Drop fields that fail validation instead of failing the whole request."""
    fields = {k: v for k, v in fields.items() if k in Requirements.model_fields and v is not None}
    while True:
        try:
            Requirements(**fields)
            return fields
        except ValidationError as e:
            bad = {str(err["loc"][0]) for err in e.errors() if err["loc"]}
            if not bad:
                raise
            for k in bad:
                notes.append(f"ignored invalid value for {k}: {fields.pop(k, None)!r}")


def _extract_args(message) -> dict:
    """Tool-call arguments, or a JSON object in plain content (some free models answer that way)."""
    calls = message.tool_calls or []
    if calls:
        return json.loads(calls[0].function.arguments or "{}")
    content = (message.content or "").strip()
    match = re.search(r"\{.*\}", content, re.S)
    if match:
        data = json.loads(match.group(0))
        # tolerate {"name": "set_requirements", "arguments": {...}} wrappers
        return data.get("arguments") or data.get("parameters") or data
    raise RuntimeError("model returned neither a tool call nor JSON")


async def _parse_with_llm(text: str, settings: dict) -> tuple[dict, list[str], str]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(base_url=settings["base_url"], api_key=settings["api_key"], timeout=Config.LLM_TIMEOUT_S,
                         max_retries=1, default_headers=settings.get("extra_headers"))
    resp = await client.chat.completions.create(
        model=settings["model"],
        temperature=0,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}],
        tools=[_tool_schema()],
        tool_choice={"type": "function", "function": {"name": "set_requirements"}},
        extra_body=settings.get("extra_body"),
    )
    args = _extract_args(resp.choices[0].message)
    assumptions = [str(a) for a in args.pop("assumptions", []) or []]
    # with OpenRouter fallbacks the model that answered may differ from the one requested
    return args, assumptions, resp.model or settings["model"]


_NUM = r"(\d+(?:\.\d+)?)"
HOVER_WINDOW = 10   # a stated hover throttle is a requirement, so allow +/- this many % around it


def parse_with_rules(text: str) -> tuple[dict, list[str]]:
    """Keyword/regex fallback. Handles the common phrasings; anything else stays at defaults."""
    t = text.lower()
    out: dict = {}
    notes: list[str] = []

    if re.search(r"\bx8\b", t):
        out.update(rotor_count=8, coaxial=True)
    elif re.search(r"\by6\b", t):
        out.update(rotor_count=6, coaxial=True)
    elif re.search(r"\b(octo\w*|8[ -]?rotor\w*)", t):
        out["rotor_count"] = 8
    elif re.search(r"\b(hexa?\w*|6[ -]?rotor\w*)", t):
        out["rotor_count"] = 6
    elif re.search(r"\b(quad\w*|4[ -]?rotor\w*)", t):
        out["rotor_count"] = 4
    if "coax" in t:
        out["coaxial"] = True
    rotors = out.get("rotor_count", 4)

    total, per_motor = None, None
    for m in re.finditer(_NUM + r"\s*(kg|g)\b", t):
        value = float(m.group(1)) / (1000 if m.group(2) == "g" else 1)
        tail = t[m.end(): m.end() + 20]
        if re.match(r"\s*(per|each|/)\s*(motor|rotor|arm)?", tail) or tail.lstrip().startswith("of thrust"):
            per_motor = value
        elif total is None:
            total = value
    if total is not None:
        out["mass_kg"] = total
    elif per_motor is not None:
        out["mass_kg"] = per_motor * rotors
        notes.append(f"{per_motor:g} kg per motor × {rotors} rotors = {per_motor * rotors:g} kg total")
    if re.search(r"\b(dry|without (the )?(motors|propulsion)|excluding motors)\b", t):
        out["mass_mode"] = "dry"

    m = re.search(_NUM + r"\s*%", t)
    if m:
        target = float(m.group(1))
        out.update(hover_throttle_target=target,
                   hover_throttle_min=max(target - HOVER_WINDOW, 0), hover_throttle_max=min(target + HOVER_WINDOW, 100))
        notes.append(f"hover at {target:g}% read as a {target - HOVER_WINDOW:g}–{target + HOVER_WINDOW:g}% window")
    m = re.search(r"\b(\d{1,2})\s*s\b", t)
    if m:
        out["cells_allowed"] = [int(m.group(1))]
    m = re.search(r"esc[^.]{0,20}?" + _NUM + r"\s*a\b|" + _NUM + r"\s*a\s*esc", t)
    if m:
        out["max_peak_current_a"] = float(m.group(1) or m.group(2))
    m = re.search(_NUM + r"\s*(?:\"|in\b|inch)", t)
    if m:
        out["max_prop_diameter_in"] = float(m.group(1))
        notes.append(f'treated {m.group(1)}" as the largest prop the frame fits')
    m = re.search(r"\b(?:t/w|tw|thrust[- ]to[- ]weight)\b[^0-9]{0,10}" + _NUM, t)
    if m:
        out["min_thrust_to_weight"] = float(m.group(1))
    m = re.search(_NUM + r"\s*mah", t)
    if m:
        out["battery_capacity_mah"] = float(m.group(1))
    m = re.search(r"(?:altitude|elevation)[^0-9]{0,12}" + _NUM + r"\s*m\b|" + _NUM + r"\s*m\s*(?:altitude|elevation|asl|amsl)", t)
    if m:
        out["altitude_m"] = float(m.group(1) or m.group(2))
    m = re.search(r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:°\s*c|deg(?:ree)?s?|celsius|c)\b", t)
    if m:
        out["ambient_temp_c"] = float(m.group(1))
    m = re.search(r"density[- ]altitude[^0-9]{0,12}" + _NUM, t)
    if m:
        alt = float(m.group(1))
        out["altitude_m"] = alt
        if "ambient_temp_c" not in out:
            out["ambient_temp_c"] = round(isa_temp_c(alt), 1)
            notes.append(f"density altitude {alt:g} m read as {alt:g} m elevation at the ISA temperature "
                         f"{out['ambient_temp_c']:g} °C")

    if re.search(r"low(est)?[- ]?(amp|current)|less (amp|current)|min(imum)? (amp|current)", t):
        out["objective"] = "min_hover_current"
    elif re.search(r"flight time|endurance|longest|long flight", t):
        out["objective"] = "max_flight_time"
    elif re.search(r"\b(light(est|weight)?)\b", t) and "efficien" not in t:
        out["objective"] = "min_propulsion_mass"
    elif "efficien" in t:
        out["objective"] = "max_hover_efficiency"

    return out, notes


async def parse_request(text: str) -> dict:
    """Returns {'requirements': {...only the fields that were set...}, 'assumptions': [...], 'parser': str}."""
    notes: list[str] = []
    settings = Config.llm_settings()
    parser = "rules"
    fields: dict = {}
    if settings:
        try:
            fields, notes, served_by = await _parse_with_llm(text, settings)
            parser = f"llm:{served_by}"
        except Exception as e:  # unreachable server, model without tool support, bad JSON...
            notes = [f"Couldn't reach the language model {settings['model']} ({type(e).__name__}), "
                     f"so the keyword reader was used"]
            fields = {}
    if parser == "rules":
        fields, rule_notes = parse_with_rules(text)
        notes += rule_notes
    fields = _validated(fields, notes)
    return {"requirements": fields, "assumptions": notes, "parser": parser}
