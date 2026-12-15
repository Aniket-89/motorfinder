import asyncio

import pytest

from conftest import build_catalog, build_setup
from app import agent
from app.agent import parse_question_with_rules
from app.analysis import run_question
from app.config import Config
from app.schema import Question, Requirements, SweepSpec


@pytest.mark.parametrize("text,intent,motors", [
    ("how does the U11 II do at 3000 m on a 18 kg hexa", "lookup", ["U11 II"]),
    ("what does the MN801S draw on a 10 kg quad", "lookup", ["MN801S"]),
    ("compare MN801S vs U11 II on a 20 kg octo", "compare", ["MN801S", "U11 II"]),
    ("show efficiency from 0 to 4000 m every 1000 m, quad 10 kg", "sweep", []),
    ("how much can this hexa lift at 2500 m", "max_payload", []),
    ("max payload for a 6 kg dry quad with MN801-S KV120", "max_payload", ["MN801-S KV120"]),
    ("10 kg quad, low amps", "select", []),
    ("X8 heavy lift 25 kg AUW, longest flight time with 22000mah, altitude 2000 m", "select", []),
    ("hexa, 2kg per motor hovering at 45%, 12S, ESC 40A, frame fits 22 inch props", "select", []),
    ("compare U11 II and MN801S from 0 to 3000 m", "sweep", ["U11 II", "MN801S"]),
])
def test_rules_intent(text, intent, motors):
    q = parse_question_with_rules(text)[0]
    assert q["intent"] == intent
    assert sorted(m.lower() for m in q["motors"]) == sorted(m.lower() for m in motors)


def test_sweep_range_parsed():
    q = parse_question_with_rules("show efficiency from 0 to 4000 m every 1000 m, quad 10 kg")[0]
    assert q["sweep"] == {"variable": "altitude_m", "start": 0, "stop": 4000, "step": 1000,
                          "metrics": ["hover_efficiency_gw"]}


def test_sweep_without_step_uses_five_values():
    q = parse_question_with_rules("throttle from 10 to 40 degrees for a 12 kg quad")[0]
    assert q["sweep"]["variable"] == "ambient_temp_c"
    assert (q["sweep"]["start"], q["sweep"]["stop"], q["sweep"]["step"]) == (10, 40, 7.5)
    assert q["sweep"]["metrics"] == ["hover_throttle_pct"]


def test_sweep_mass_variable():
    q = parse_question_with_rules("show current for weights from 8 to 14 kg every 2 kg on a quad")[0]
    assert q["sweep"]["variable"] == "mass_kg"
    assert q["sweep"]["metrics"] == ["hover_current_a"]


def test_rules_at_altitude_phrase():
    fields = agent.parse_with_rules("how much can this hexa lift at 2500 m")[0]
    assert fields["altitude_m"] == 2500


def test_parse_request_returns_question():
    Config.LLM_PROVIDER = "none"
    res = asyncio.run(agent.parse_request("compare MN801S vs U11 II on a 20 kg octo"))
    assert res["question"]["intent"] == "compare"
    assert res["requirements"]["rotor_count"] == 8


def test_llm_tool_schema_has_question_fields():
    props = agent._tool_schema()["function"]["parameters"]["properties"]
    assert props["intent"]["enum"] == ["select", "lookup", "compare", "sweep", "max_payload"]
    assert {"motors", "sweep_variable", "sweep_start", "sweep_stop", "sweep_step"} <= set(props)


def test_split_llm_args():
    fields, q = agent.split_question({"mass_kg": 10, "intent": "sweep", "motors": ["U11 II"],
                                      "sweep_variable": "altitude_m", "sweep_start": 0, "sweep_stop": 2000})
    assert fields == {"mass_kg": 10}
    assert q["sweep"]["step"] == 500 and q["motors"] == ["U11 II"]


def test_sweep_intent_without_range_falls_back_to_select():
    fields, q = agent.split_question({"intent": "sweep"})
    assert q["intent"] == "select"


# --- run_question dispatch ---
CAT = build_catalog(build_setup("MN801-S KV120", "mn"))
REQ = Requirements(mass_kg=12, rotor_count=4)


@pytest.mark.parametrize("intent,extra", [
    ("lookup", {"motors": ["MN801S"]}),
    ("compare", {"motors": ["MN801S"]}),
    ("sweep", {"motors": ["MN801S"], "sweep": SweepSpec(variable="altitude_m", start=0, stop=1000, step=500)}),
    ("max_payload", {"motors": ["MN801S"]}),
])
def test_run_question_dispatches(intent, extra):
    out = run_question(CAT, Question(intent=intent, requirements=REQ, **extra))
    assert out["intent"] == intent and out["table"]["rows"]


def test_run_question_select():
    out = run_question(CAT, Question(requirements=REQ))
    assert out["intent"] == "select" and "selection" in out


# --- final review: sweep variable follows the unit ---
@pytest.mark.parametrize("text,variable,start,stop", [
    ("temperature from 0 to 40 C at 2000 m elevation for MN801-S", "ambient_temp_c", 0, 40),
    ("sweep weight from 10 to 20 kg at 3000 m altitude", "mass_kg", 10, 20),
    ("payload from 500 to 1500 g on a quad", "mass_kg", 0.5, 1.5),
    ("altitude from 0 to 3000 for a 10 kg quad", "altitude_m", 0, 3000),
])
def test_sweep_variable_follows_unit(text, variable, start, stop):
    s = parse_question_with_rules(text)[0]["sweep"]
    assert (s["variable"], s["start"], s["stop"]) == (variable, start, stop)


def test_sweep_keeps_stated_elevation():
    fields = agent.parse_with_rules("temperature from 0 to 40 C at 2000 m elevation for MN801-S")[0]
    assert fields["altitude_m"] == 2000
