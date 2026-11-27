"""Read-only proof (TOOLS.md Convention 1): every registered tool, run over the fixture graph with valid, unknown
and malformed inputs, leaves the store byte-for-byte unchanged (`Store.digest()` before == after)."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from recall import tools
from recall.store import Store
from recall.tools import TraceRegistry, run_tool

MINI = Path(__file__).parent / "fixtures" / "mini"


def _ids(name: str, field: str) -> list[str]:
    return sorted({json.loads(line)[field] for line in (MINI / name).read_text().splitlines() if line.strip()})


def every_call() -> list[tuple[str, dict]]:
    """Each tool on every fixture ID it accepts, plus unknown and malformed inputs (error paths read too)."""
    lots, batches = _ids("lots.jsonl", "lot_id"), _ids("batches.jsonl", "batch_id")
    triggers = _ids("alerts.jsonl", "alert_id") + _ids("complaints.jsonl", "complaint_id")
    calls: list[tuple[str, dict]] = []
    calls += [("get_trigger", {"trigger_id": t}) for t in [*triggers, "A-999", "C-999", "bad"]]
    for ingredient in ["lidocaine", "lignocaine", "menthol", "ketoprofen", "unobtainium", ""]:
        calls.append(("find_lots", {"ingredient": ingredient, "supplier_id": None, "received_from": None,
                                    "received_to": None}))
    calls.append(("find_lots", {"ingredient": "lidocaine", "supplier_id": "SUP-B", "received_from": "2026-10-01",
                                "received_to": "2026-10-31"}))
    calls += [("trace_forward", {"lot_ids": [lot]}) for lot in lots]
    calls += [("trace_forward", {"lot_ids": [*lots, "LOT-9999"]}), ("trace_forward", {"lot_ids": []})]
    calls += [("trace_backward", {"dispense_id": d}) for d in [*_ids("dispenses.jsonl", "dispense_id"), "D-99999"]]
    calls += [("get_batch_record", {"batch_id": b}) for b in [*batches, "B-99999", "x"]]
    for room in [*_ids("rooms.jsonl", "room_id"), "RM-3-1", "x"]:
        calls.append(("get_env_readings", {"room_id": room, "from": "2026-01-01", "to": "2026-12-31"}))
    calls += [("get_coa", {"lot_id": lot}) for lot in [*lots, "LOT-9999", "x"]]
    nulls = {"lot_ids": None, "batch_ids": None, "formula_id": None, "window_from": None, "window_to": None}
    calls += [
        ("find_related_complaints", {**nulls, "lot_ids": lots}),
        ("find_related_complaints", {**nulls, "batch_ids": batches}),
        ("find_related_complaints", {**nulls, "formula_id": "SHF-002", "window_from": "2026-10-01"}),
        ("find_related_complaints", {**nulls, "lot_ids": ["LOT-9999"]}),
        ("find_related_complaints", nulls),
    ]
    return calls


def test_every_registered_tool_is_exercised() -> None:
    assert {name for name, _ in every_call()} == set(tools.TOOLS)


def test_running_every_tool_leaves_the_store_unchanged() -> None:
    store = Store.from_dir(MINI)
    before = store.digest()
    registry = TraceRegistry()
    outputs = [run_tool(store, registry, name, args) for name, args in every_call()]
    assert store.digest() == before
    assert any("error" not in o for o in outputs) and any("error" in o for o in outputs)  # both paths ran
    assert registry.ids()  # trace state lives outside the store


def test_digest_detects_a_different_store(tmp_path: Path) -> None:
    """Guards against a vacuous proof: different contents give a different digest."""
    for src in MINI.glob("*.jsonl"):
        shutil.copy(src, tmp_path / src.name)
    with (tmp_path / "env_readings.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"reading_id": "ENV-00099", "room_id": "RM-2-1", "taken_at": "2026-10-01T08:00:00-05:00",
                             "kind": "surface", "value": 1.0, "action_level_exceeded": False, "synthetic": True}))
    assert Store.from_dir(MINI).digest() == Store.from_dir(MINI).digest()
    assert Store.from_dir(MINI).digest() != Store.from_dir(tmp_path).digest()


def test_store_refuses_writes() -> None:
    store = Store.from_dir(MINI)
    with pytest.raises(sqlite3.OperationalError):
        store.query("DELETE FROM lots")
