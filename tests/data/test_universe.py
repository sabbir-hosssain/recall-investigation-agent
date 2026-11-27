"""S1.1: generator determinism, schema validity and the spec-labelled edges (lot -> batch -> dispense -> patient)."""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from recall.schema import UNIVERSE_FILES, SupplierName

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # `data` is a namespace package at the repo root
from data.generator import build

UNIVERSE = ROOT / "data" / "universe"
LABELS = {"expected_lots_traced", "expected_affected_patient_ids", "expected_root_cause", "acceptable_actions",
          "must_escalate", "required_tools", "split", "category"}
ACTIONS = {"RECALL_CANDIDATE", "QUARANTINE_LOTS", "MONITOR", "CLOSE_NO_IMPACT", "ESCALATE_INSUFFICIENT_DATA"}
SEED = tomllib.loads((ROOT / "config.toml").read_text())["universe"]["seed"]


def _rows(name: str) -> list[dict]:
    return [json.loads(line) for line in (UNIVERSE / name).read_text().splitlines()]


def _specs() -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted((ROOT / "data" / "scenarios").glob("*.yaml"))]


def test_seed_is_pinned() -> None:
    assert SEED == 20261127


def test_build_is_byte_identical(tmp_path: Path) -> None:
    for run in ("a", "b"):
        build.dump(build.build_records(_specs(), SEED), tmp_path / run)
    for name in UNIVERSE_FILES:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
        assert (tmp_path / "a" / name).read_bytes() == (UNIVERSE / name).read_bytes(), f"{name} is stale: make universe"


def test_files_validate_and_are_synthetic() -> None:
    assert sorted(p.name for p in UNIVERSE.glob("*.jsonl")) == sorted(UNIVERSE_FILES)
    for name, model in UNIVERSE_FILES.items():
        rows = _rows(name)
        assert rows, name
        for row in rows:
            assert row["synthetic"] is True
            model.model_validate(row)


def test_names_only_in_patients() -> None:
    names = {p["name"] for p in _rows("patients.jsonl")}
    for name in UNIVERSE_FILES:
        if name != "patients.jsonl":
            text = (UNIVERSE / name).read_text()
            assert not any(n in text for n in names), name


def test_suppliers_and_ingredients_and_formulas() -> None:
    assert {s["name"] for s in _rows("suppliers.jsonl")} == {s.value for s in SupplierName}
    master = yaml.safe_load((ROOT / "data/formulas/ingredient_master.yaml").read_text())
    known = {i["name"] for i in master["ingredients"]}
    lots = {lot["lot_id"]: lot for lot in _rows("lots.jsonl")}
    assert all(lot["ingredient"] in known for lot in lots.values())
    for b in _rows("batches.jsonl"):
        formula = yaml.safe_load((ROOT / "data/formulas" / f"{b['formula_id']}.yaml").read_text())
        needed = {i["name"] for i in formula["ingredients"]}
        assert {lots[x]["ingredient"] for x in b["ingredient_lot_ids"]} == needed, b["batch_id"]


def test_three_specs_with_all_labels() -> None:
    specs = _specs()
    assert {s["category"] for s in specs} == {"explicit_alert", "complaint_to_lot", "no_impact"}
    for s in specs:
        assert s["synthetic"] is True
        assert LABELS <= set(s), s["scenario_id"]
        assert set(s["acceptable_actions"]) <= ACTIONS
        assert s["split"] in {"dev", "test"}


@pytest.mark.parametrize("spec", _specs(), ids=lambda s: s["scenario_id"])
def test_labelled_edges_exist(spec: dict) -> None:
    lots = {r["lot_id"] for r in _rows("lots.jsonl")}
    batches = _rows("batches.jsonl")
    dispenses = _rows("dispenses.jsonl")
    patients = {r["patient_id"] for r in _rows("patients.jsonl")}
    traced = spec["expected_lots_traced"]
    assert set(traced) <= lots
    batch_ids = {b["batch_id"] for b in batches if set(b["ingredient_lot_ids"]) & set(traced)}
    reached = {d["patient_id"] for d in dispenses if d["batch_id"] in batch_ids}
    assert reached == set(spec["expected_affected_patient_ids"])
    assert reached <= patients
    if spec["category"] == "no_impact":
        assert not batch_ids
    else:
        assert batch_ids
    trig = spec["trigger"]
    if trig["kind"] == "alert":
        alert = next(a for a in _rows("alerts.jsonl") if a["alert_id"] == trig["alert_id"])
        assert alert["lot_ids"] == trig["lot_ids"] == traced
    else:
        complaint = next(c for c in _rows("complaints.jsonl") if c["complaint_id"] == trig["complaint_id"])
        d = next(d for d in dispenses if d["dispense_id"] == complaint["dispense_id"])
        assert d["patient_id"] == complaint["patient_id"]
        b = next(b for b in batches if b["batch_id"] == d["batch_id"])
        assert set(b["ingredient_lot_ids"]) & set(traced)


# --- S2.1: full universe ---------------------------------------------------------------------------------------

TARGETS = {"lots.jsonl": 40, "batches.jsonl": 60, "dispenses.jsonl": 300, "patients.jsonl": 150}


@pytest.mark.parametrize("name", sorted(TARGETS))
def test_sizes_within_25_percent(name: str) -> None:
    n, target = len(_rows(name)), TARGETS[name]
    assert target * 0.75 <= n <= target * 1.25, (name, n)


def test_three_sites_rooms_and_readings() -> None:
    assert {s["name"] for s in _rows("sites.jsonl")} == {"SH North", "SH Central", "SH South"}
    site_ids = {s["site_id"] for s in _rows("sites.jsonl")}
    rooms = {r["room_id"]: r["site_id"] for r in _rows("rooms.jsonl")}
    assert set(rooms.values()) == site_ids
    assert {r["room_id"] for r in _rows("env_readings.jsonl")} == set(rooms)
    assert {b["site_id"] for b in _rows("batches.jsonl")} == site_ids
    assert all(rooms[b["room_id"]] == b["site_id"] for b in _rows("batches.jsonl"))


def test_referential_integrity() -> None:
    lots = {r["lot_id"] for r in _rows("lots.jsonl")}
    batches = {r["batch_id"]: r for r in _rows("batches.jsonl")}
    patients = {r["patient_id"]: r for r in _rows("patients.jsonl")}
    dispenses = _rows("dispenses.jsonl")
    sites = {s["site_id"] for s in _rows("sites.jsonl")}
    suppliers = {s["supplier_id"] for s in _rows("suppliers.jsonl")}
    assert all(lot["supplier_id"] in suppliers for lot in _rows("lots.jsonl"))
    assert all(set(b["ingredient_lot_ids"]) <= lots for b in batches.values())
    assert all(p["home_site_id"] in sites for p in patients.values())
    for d in dispenses:
        assert d["batch_id"] in batches and d["patient_id"] in patients
        assert d["dispensed_at"] >= batches[d["batch_id"]]["compounded_at"]
        assert d["channel"] == patients[d["patient_id"]]["channel"]
    dispense_ids = {d["dispense_id"] for d in dispenses}
    for c in _rows("complaints.jsonl"):
        assert c["patient_id"] in patients and (c["dispense_id"] is None or c["dispense_id"] in dispense_ids)
    for a in _rows("alerts.jsonl"):
        assert a["supplier_id"] in suppliers and set(a["lot_ids"]) <= lots
    for name, key in [("lots.jsonl", "lot_id"), ("batches.jsonl", "batch_id"), ("patients.jsonl", "patient_id"),
                      ("dispenses.jsonl", "dispense_id"), ("dispenses.jsonl", "rx_id")]:
        ids = [r[key] for r in _rows(name)]
        assert len(ids) == len(set(ids)), (name, key)


def test_channels_and_cross_site_patients() -> None:
    patients = {r["patient_id"]: r for r in _rows("patients.jsonl")}
    batches = {r["batch_id"]: r for r in _rows("batches.jsonl")}
    dispenses = _rows("dispenses.jsonl")
    assert {p["channel"] for p in patients.values()} == {"walk_in", "eRx", "TeleHealthSH"}
    assert {d["channel"] for d in dispenses} == {"walk_in", "eRx", "TeleHealthSH"}
    served: dict[str, set[str]] = {}
    for d in dispenses:
        served.setdefault(d["patient_id"], set()).add(batches[d["batch_id"]]["site_id"])
    cross = [p for p, sites in served.items() if sites - {patients[p]["home_site_id"]}]
    assert len(cross) >= 10
    assert {patients[p]["home_site_id"] for p in cross} == {"SITE-1", "SITE-2", "SITE-3"}
