import io

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.config import Config
from app.main import app


@pytest.fixture(scope="module")
def client():
    Config.LLM_PROVIDER = "none"
    with TestClient(app) as c:
        yield c


SWEEP_Q = {"intent": "sweep", "motors": ["MN801-S KV120"],
           "sweep": {"variable": "altitude_m", "start": 0, "stop": 2000, "step": 1000},
           "requirements": {"mass_kg": 20, "rotor_count": 8}}


def test_question_sweep_returns_table(client):
    r = client.post("/api/question", json=SWEEP_Q)
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] == "sweep" and body["table"]["rows"]
    assert any(c["key"].endswith("@2000") for c in body["table"]["columns"])


def test_question_error_is_422_with_message(client):
    r = client.post("/api/question", json={"intent": "lookup", "motors": [], "requirements": {}})
    assert r.status_code == 422
    assert "name at least one motor" in r.json()["detail"]


def test_export_xlsx(client):
    table = client.post("/api/question", json=SWEEP_Q).json()["table"]
    r = client.post("/api/export?format=xlsx", json=table)
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert 'filename="' in r.headers["content-disposition"] and ".xlsx" in r.headers["content-disposition"]
    assert openpyxl.load_workbook(io.BytesIO(r.content)).sheetnames == ["Results", "About"]


def test_export_csv_has_bom_for_excel(client):
    table = client.post("/api/question", json=SWEEP_Q).json()["table"]
    r = client.post("/api/export?format=csv", json=table)
    assert r.content.startswith("﻿".encode("utf-8"))
    assert r.headers["content-type"].startswith("text/csv")


def test_export_rejects_unknown_format(client):
    assert client.post("/api/export?format=pdf", json={"title": "t", "columns": [], "rows": [], "notes": [],
                                                       "inputs": {}}).status_code == 422


def test_ask_select_still_returns_selection(client):
    body = client.post("/api/ask", json={"text": "10 kg quad"}).json()
    assert body["intent"] == "select" and "selection" in body and body.get("analysis") is None


def test_ask_compare_returns_analysis_and_shortlist(client):
    body = client.post("/api/ask", json={"text": "compare MN801S vs U11 II on a 20 kg octo"}).json()
    assert body["intent"] == "compare"
    assert body["analysis"]["table"]["rows"] and "selection" in body
    assert body["question"]["motors"] == ["MN801S", "U11 II"]


def test_ask_unanswerable_question_reports_error_not_500(client):
    body = client.post("/api/ask", json={"text": "how much can this hexa lift at 5999 m with hover under 1%",
                                         "base": {"hover_throttle_max": 1}}).json()
    assert body["intent"] == "max_payload"
    assert body.get("error") or body["analysis"] is not None


def test_curve_with_missing_temperatures_is_valid_json(client):
    from app.main import state
    s = next(s for s in state["catalog"].setups if any(t != t for t in s.curve["temp_c"]))   # has NaN temps
    r = client.get("/api/curve", params={"setup_id": s.setup_id})
    assert r.status_code == 200
    assert None in r.json()["temp_c"]
