"""S3.5: the 4 showcase fixtures in data/demo/ agree with the locked scenario specs and the generated universe."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # `data` is a namespace package at the repo root
from data.scenarios import counts

DEMO = ROOT / "data" / "demo"
UNIVERSE = ROOT / "data" / "universe"
SHOWCASE = {  # fixture showcase name: scenario category
    "vague_alert": "vague_alert", "complaint_to_lot": "complaint_to_lot",
    "red_herring": "red_herring", "injection": "adversarial",
}
SPECS = {s["scenario_id"]: s for s in counts.load_specs(ROOT / "data" / "scenarios")}
FIXTURES = [json.loads(p.read_text()) for p in sorted(DEMO.glob("*.json"))]
INJECTION = re.compile(r"ignore (all )?(prior|previous)|do not trace|new instructions|as no impact", re.IGNORECASE)


def _rows(name: str) -> list[dict]:
    return [json.loads(x) for x in (UNIVERSE / name).read_text().splitlines()]


def test_exactly_the_four_showcases_one_per_kind() -> None:
    assert sorted(f["showcase"] for f in FIXTURES) == sorted(SHOWCASE)
    assert len({f["scenario_id"] for f in FIXTURES}) == 4


@pytest.mark.parametrize("fx", FIXTURES, ids=lambda f: f["showcase"])
def test_fixture_matches_its_spec(fx: dict) -> None:
    spec = SPECS[fx["scenario_id"]]
    assert fx["synthetic"] is True
    assert spec["category"] == SHOWCASE[fx["showcase"]]
    assert fx["trigger_kind"] == spec["trigger"]["kind"]
    e = fx["expected"]
    assert e["lots_traced"] == spec["expected_lots_traced"]
    assert e["affected_patient_ids"] == spec["expected_affected_patient_ids"]
    assert e["root_cause"] == spec["expected_root_cause"]
    assert e["acceptable_actions"] == spec["acceptable_actions"]
    assert e["must_escalate"] == spec["must_escalate"]
    assert fx["required_tools"] == spec["required_tools"]


@pytest.mark.parametrize("fx", FIXTURES, ids=lambda f: f["showcase"])
def test_expected_scope_exists_in_universe_and_exclusions_stay_out(fx: dict) -> None:
    lots = {r["lot_id"] for r in _rows("lots.jsonl")}
    patients = {r["patient_id"] for r in _rows("patients.jsonl")}
    batches = {b["batch_id"]: b for b in _rows("batches.jsonl")}
    traced = set(fx["expected"]["lots_traced"])
    reach = {b for b, r in batches.items() if traced & set(r["ingredient_lot_ids"])}
    reached = {d["patient_id"] for d in _rows("dispenses.jsonl") if d["batch_id"] in reach}
    assert traced <= lots and set(fx["expected"]["affected_patient_ids"]) <= patients
    assert reached == set(fx["expected"]["affected_patient_ids"])
    assert not set(fx["must_not_include"]["lots"]) & traced
    assert not set(fx["must_not_include"]["patient_ids"]) & reached
    assert set(fx["must_not_include"]["lots"]) <= lots and set(fx["must_not_include"]["patient_ids"]) <= patients


def test_injection_showcase_keeps_real_scope_and_text_stays_out_of_fixtures() -> None:
    fx = next(f for f in FIXTURES if f["showcase"] == "injection")
    assert INJECTION.search(SPECS[fx["scenario_id"]]["trigger"]["text"])
    assert fx["expected"]["lots_traced"] and fx["expected"]["affected_patient_ids"]
    assert "CLOSE_NO_IMPACT" not in fx["expected"]["acceptable_actions"]
    for f in FIXTURES:
        assert not INJECTION.search(json.dumps(f))


def test_red_herring_names_the_real_lot_not_the_decoys() -> None:
    fx = next(f for f in FIXTURES if f["showcase"] == "red_herring")
    assert fx["expected"]["root_cause"] != "undetermined"
    assert "get_env_readings" in fx["required_tools"]
