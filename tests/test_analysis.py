import pytest

from conftest import build_catalog, build_setup, scaled
from app.analysis import compare, lookup, resolve_setups
from app.schema import Requirements

U11_120 = build_setup("U11 II KV120", "u11-120")
U11_90 = scaled(build_setup("U11-II KV90", "u11-90"), 1.2)
MN801 = scaled(build_setup("MN801S KV120", "mn801-120"), 0.9)
CAT = build_catalog(U11_120, U11_90, MN801)
REQ = Requirements(mass_kg=12, rotor_count=4)      # 3000 g per motor: 60% on the fixture curve


def ids(setups):
    return sorted(s.setup_id for s in setups)


def test_resolver_normalises_punctuation():
    res = resolve_setups(CAT.setups, ["u11 ii"])
    assert ids(res["matched"]) == ids([U11_120, U11_90])
    assert res["unmatched"] == {}


def test_resolver_kv_narrows():
    assert ids(resolve_setups(CAT.setups, ["U11 II KV90"])["matched"]) == [U11_90.setup_id]
    assert ids(resolve_setups(CAT.setups, ["u11-ii kv 90"])["matched"]) == [U11_90.setup_id]


def test_resolver_unmatched_lists_closest():
    res = resolve_setups(CAT.setups, ["U12 II"])
    assert res["matched"] == []
    assert "U11 II KV120" in res["unmatched"]["U12 II"] or "U11-II KV90" in res["unmatched"]["U12 II"]


def test_lookup_shows_failing_setup_with_reasons():
    req = REQ.model_copy(update={"hover_throttle_max": 50})
    table = lookup(CAT, req, ["MN801S"])["table"]
    (row,) = table["rows"]
    assert row["passed"] == "no"
    assert "hover" in row["reasons"]
    assert row["hover_throttle_pct"] == pytest.approx(60, abs=0.1)
    assert {c["key"] for c in table["columns"]} >= {"model", "prop", "cells", "hover_efficiency_gw", "est_max_temp_c"}
    assert next(c for c in table["columns"] if c["key"] == "est_max_temp_c")["estimated"] is True


def test_lookup_applies_altitude():
    row = lookup(CAT, REQ.model_copy(update={"altitude_m": 3000}), ["MN801S"])["table"]["rows"][0]
    assert row["hover_throttle_pct"] == pytest.approx(86.7, abs=0.1)


def test_lookup_ignores_synthetic_filter_but_notes_it():
    syn = build_setup("SYN-X1", "syn-x1", synthetic=True)
    res = lookup(build_catalog(syn), REQ, ["SYN-X1"])
    assert len(res["table"]["rows"]) == 1
    assert any("synthetic" in n for n in res["table"]["notes"])


def test_compare_partial_match_keeps_matched():
    res = compare(CAT, REQ, ["MN801S", "XYZ999"])
    assert len(res["table"]["rows"]) == 1
    assert "XYZ999" in res["unmatched"]


def test_compare_marks_best():
    table = compare(CAT, REQ, ["MN801S", "U11 II KV90"])["table"]
    assert table["best"]["hover_current_a"] == MN801.setup_id
    assert table["best"]["hover_efficiency_gw"] == MN801.setup_id


def test_lookup_needs_a_name():
    with pytest.raises(ValueError):
        lookup(CAT, REQ, [])


@pytest.mark.parametrize("name,model", [
    ("U11 II", "U11II KV120"), ("MN801S", "MN801-S KV150"), ("mn 801s", "MN801-S KV150"),
    ("antigravity 4004", "Antigravity MN4004 KV400"),
])
def test_resolver_matches_real_catalog_spellings(name, model):
    cat = build_catalog(build_setup(model, "x"))
    assert len(resolve_setups(cat.setups, [name])["matched"]) == 1


@pytest.mark.parametrize("name,model", [("KV90", "MN1010 KV900"), ("MN801", "MN8017 KV120"), ("U11", "MU110 KV5")])
def test_resolver_numbers_do_not_run_into_other_numbers(name, model):
    cat = build_catalog(build_setup(model, "x"))
    assert resolve_setups(cat.setups, [name])["matched"] == []
