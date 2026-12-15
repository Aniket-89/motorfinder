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
from .schema import Requirements, SweepSpec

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

Question type (`intent`):
- "how does X do", "what does X draw", "performance of X" -> intent=lookup, motors=[X].
- "compare X and Y", "X vs Y" -> intent=compare, motors=[X, Y].
- "from A to B", "every N m", "at different altitudes/temperatures/weights" -> intent=sweep with sweep_variable
  (altitude_m, ambient_temp_c or mass_kg), sweep_start, sweep_stop and sweep_step; named motors go in motors.
- "how much can it lift", "max payload", "max take-off weight" -> intent=max_payload.
- anything else -> intent=select.
Copy motor names exactly as the user wrote them; never invent or complete a motor name.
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
    props["intent"] = {"type": "string", "enum": ["select", "lookup", "compare", "sweep", "max_payload"],
                       "description": "Which calculation the user wants"}
    props["motors"] = {"type": "array", "items": {"type": "string"},
                       "description": "Motor names as the user wrote them (lookup, compare, or to limit a sweep/payload)"}
    props["sweep_variable"] = {"type": "string", "enum": ["altitude_m", "ambient_temp_c", "mass_kg"],
                               "description": "Input to vary in a sweep"}
    props["sweep_start"] = {"type": "number", "description": "First sweep value"}
    props["sweep_stop"] = {"type": "number", "description": "Last sweep value"}
    props["sweep_step"] = {"type": "number", "description": "Step between sweep values (omit if not stated)"}
    props["assumptions"] = {"type": "array", "items": {"type": "string"},
                            "description": "Interpretations you made, one short sentence each"}
    return {
        "type": "function",
        "function": {
            "name": "set_requirements",
            "description": "Set the question type and motor selection parameters extracted from the request",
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
_TEMP = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(°\s*c|deg(?:ree)?s?|celsius|c)\b")
_AMBIENT_WORDS = re.compile(r"ambient|\bair\b|outside|weather|\bhot\b|\bcold\b|winter|summer|\bday\b|\boat\b")
_MOTOR_WORDS = re.compile(r"motor|stay\s+(?:below|under)")
_LIMIT_JUST_BEFORE = re.compile(r"(?:below|under|max(?:imum)?|limit|exceed(?:ing)?|up to)\s*$")
_BATTERY_NEAR = re.compile(r"mah|lipo|li-?ion|batter|\bpack\b|\b\d+\s*s\b")


def _read_temperatures(t: str, out: dict) -> None:
    """Air temperature vs motor temperature limit, decided per number by the nearest words before it.

    "25c" next to mAh/LiPo/battery is a C-rating, not a temperature. The first value found for each field wins.
    """
    prev_end = 0
    for m in _TEMP.finditer(t):
        before = t[prev_end:m.start()][-30:]
        after = t[m.end():m.end() + 15]
        prev_end = m.end()
        if m.group(2) == "c" and _BATTERY_NEAR.search(t[max(0, m.start() - 20):m.end() + 20]):
            continue
        last = lambda rx: max((x.end() for x in rx.finditer(before)), default=-1)  # noqa: E731
        motor_limit = (_LIMIT_JUST_BEFORE.search(before) is not None
                       or last(_MOTOR_WORDS) > last(_AMBIENT_WORDS)
                       or (last(_AMBIENT_WORDS) < 0 and re.match(r"\s*motor", after) is not None))
        out.setdefault("max_temp_c" if motor_limit else "ambient_temp_c", float(m.group(1)))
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
    if "altitude_m" not in out:
        m = re.search(r"\bat\s+(\d{3,5})\s*m\b", t)
        if m:
            out["altitude_m"] = float(m.group(1))
    _read_temperatures(t, out)
    m = re.search(r"density[- ]altitude[^0-9]{0,12}" + _NUM, t)
    if m:
        alt = float(m.group(1))
        out["altitude_m"] = alt
        if "ambient_temp_c" not in out:
            out["ambient_temp_c"] = round(isa_temp_c(alt), 2)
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


_SWEEP_FIELDS = ("sweep_variable", "sweep_start", "sweep_stop", "sweep_step")
SWEEP_DEFAULT_VALUES = 5


def _sweep_spec(variable, start, stop, step, metrics=None) -> dict | None:
    if variable is None or start is None or stop is None:
        return None
    start, stop = float(start), float(stop)
    if stop < start:
        start, stop = stop, start
    if not step:
        step = (stop - start) / (SWEEP_DEFAULT_VALUES - 1) if stop > start else 1.0
    spec = {"variable": variable, "start": start, "stop": stop, "step": float(step)}
    if metrics:
        spec["metrics"] = metrics
    return SweepSpec(**spec).model_dump()


def split_question(args: dict) -> tuple[dict, dict]:
    """Model tool arguments -> (requirement fields, question {intent, motors, sweep})."""
    args = dict(args)
    intent = args.pop("intent", None) or "select"
    motors = [str(m) for m in (args.pop("motors", None) or []) if str(m).strip()]
    sweep = _sweep_spec(*(args.pop(k, None) for k in _SWEEP_FIELDS))
    if intent == "sweep" and sweep is None:
        intent = "select"
    return args, {"intent": intent, "motors": motors, "sweep": sweep}


# motor names as people type them: letters then digits (MN801S, U11, P80), optional -S, II/III/V2/Lite/Pro, KV
_MOTOR = re.compile(r"\b(?!kv\d)(?!x8\b)(?!y6\b)([a-z]{1,4}-?\d{1,5}(?:-?[a-z])?(?:\s+(?:ii|iii|v2(?:\.0)?|lite|pro|evo))?"
                    r"(?:\s*kv\s?\d+)?)\b")
_METRIC_WORDS = [("hover_efficiency_gw", r"efficien|g/w"), ("hover_current_a", r"\bcurrent|\bamps?\b"),
                 ("hover_throttle_pct", r"throttle"), ("hover_power_w", r"\bpower\b"),
                 ("thrust_to_weight", r"thrust[- ]to[- ]weight|t/w")]


def _motor_names(text: str) -> list[str]:
    names = []
    for m in _MOTOR.finditer(text):
        raw = m.group(1)
        if re.fullmatch(r"[a-z]\d", raw):          # single letter + one digit: frame words, not motors
            continue
        names.append(raw.upper().replace("KV ", "KV").replace(" LITE", " Lite"))
    return names


def _sweep_variable(unit: str, before: str, t: str) -> tuple[str | None, float]:
    """What a 'from A to B' range varies: by its unit first, else the nearest keyword before it."""
    if unit in ("m", "meters", "metres"):
        return "altitude_m", 1.0
    if unit.startswith("°") or unit in ("c", "deg", "degree", "degrees", "celsius"):
        return "ambient_temp_c", 1.0
    if unit == "kg":
        return "mass_kg", 1.0
    if unit == "g":
        return "mass_kg", 0.001
    words = [("altitude_m", r"altitude|elevation"), ("ambient_temp_c", r"temperature|\btemp\b"),
             ("mass_kg", r"\bweight|\bmass|payload")]
    for text in (before[-30:], t):
        hits = [(max(x.end() for x in re.finditer(rx, text)), var) for var, rx in words if re.search(rx, text)]
        if hits:
            return max(hits)[1], 1.0
    return None, 1.0


def parse_question_with_rules(text: str) -> tuple[dict, list[str]]:
    """Keyword reader for the question type: (question {intent, motors, sweep}, notes)."""
    t = text.lower()
    notes: list[str] = []
    motors = _motor_names(t)
    sweep = None
    m = re.search(r"from\s+(-?\d+(?:\.\d+)?)\s*([a-z°]*)\s+to\s+(-?\d+(?:\.\d+)?)\s*([a-z°]*)", t)
    if m:
        unit = (m.group(4) or m.group(2) or "").strip()
        variable, scale = _sweep_variable(unit, t[:m.start()], t)
        step = re.search(r"(?:every|step(?:s)? of|in steps of)\s+(\d+(?:\.\d+)?)", t)
        metrics = [k for k, pattern in _METRIC_WORDS if re.search(pattern, t)]
        sweep = _sweep_spec(variable, float(m.group(1)) * scale, float(m.group(3)) * scale,
                            float(step.group(1)) * scale if step else None, metrics or None)
        if sweep is None:
            notes.append("found a range but not what to vary (altitude, temperature or weight)")
    if sweep:
        intent = "sweep"
    elif re.search(r"how much (?:weight |payload )?can .{0,30}(?:lift|carry)|max(?:imum)? (?:payload|take-?off weight|weight)"
                   r"|payload capacity", t):
        intent = "max_payload"
    elif re.search(r"\bcompare\b|\bvs\.?\b|\bversus\b", t):
        intent = "compare"
    elif motors:
        intent = "lookup"
    else:
        intent = "select"
    if intent in ("lookup", "compare") and not motors:
        intent = "select"
        notes.append("no motor names found, so this was treated as a search")
    return {"intent": intent, "motors": motors, "sweep": sweep}, notes


async def parse_request(text: str) -> dict:
    """Returns {'requirements': {...only the fields that were set...}, 'question': {intent, motors, sweep},
    'assumptions': [...], 'parser': str}."""
    notes: list[str] = []
    settings = Config.llm_settings()
    parser = "rules"
    fields: dict = {}
    if settings:
        try:
            args, notes, served_by = await _parse_with_llm(text, settings)
            fields, question = split_question(args)
            parser = f"llm:{served_by}"
        except Exception as e:  # unreachable server, model without tool support, bad JSON...
            notes = [f"Couldn't reach the language model {settings['model']} ({type(e).__name__}), "
                     f"so the keyword reader was used"]
            fields = {}
    if parser == "rules":
        fields, rule_notes = parse_with_rules(text)
        question, q_notes = parse_question_with_rules(text)
        notes += rule_notes + q_notes
    fields = _validated(fields, notes)
    return {"requirements": fields, "question": question, "assumptions": notes, "parser": parser}
