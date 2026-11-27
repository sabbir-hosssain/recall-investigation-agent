"""`trace_forward`, `trace_backward` and the per-run trace registry (docs/TOOLS.md) on tests/fixtures/mini/.

The fixture graph (hand-built, not the generator):
  LOT-0001 (lidocaine) → B-00001 (SITE-1, complete), B-00002 (SITE-2, complete)
  LOT-0002 (menthol)   → B-00001, B-00003 (SITE-1, *missing* record), B-00004 (SITE-2, complete, never dispensed)
  LOT-0003             → nothing
  LOT-0004             → only B-00003 (missing record), so unreachable (Convention 8)
  D-00007 carries a +00:00 offset so that string order and time order disagree.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from recall import schema as s
from recall import tools
from recall.store import Store
from recall.tools import TraceRegistry, trace_backward, trace_forward

MINI = Path(__file__).parent / "fixtures" / "mini"
FORBIDDEN_KEYS = {"name", "patient_name", "prescriber"}


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(MINI)


@pytest.fixture()
def registry() -> TraceRegistry:
    return TraceRegistry()


def _keys(node: object):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def _fixture_values(name: str, field: str) -> set[str]:
    return {json.loads(line)[field] for line in (MINI / name).read_text().splitlines() if line.strip()}


# --- version ---------------------------------------------------------------------------------------------------


def test_tools_version() -> None:
    assert tools.TOOLS_VERSION == "1.0"


# --- trace_forward ---------------------------------------------------------------------------------------------


def test_forward_reaches_batches_dispenses_and_patients(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0001"])
    assert out["trace_id"] == "TR-1"
    assert out["lot_ids"] == ["LOT-0001"]
    assert out["unknown_lot_ids"] == []
    assert [b["batch_id"] for b in out["batches"]] == ["B-00001", "B-00002"]
    assert out["batches"][0] == {
        "batch_id": "B-00001", "site_id": "SITE-1", "formula_id": "SHF-002",
        "compounded_at": "2026-10-09T10:15:00-05:00", "lot_ids": ["LOT-0001"],
    }
    assert {d["dispense_id"] for d in out["dispenses"]} == {"D-00001", "D-00002", "D-00003", "D-00005", "D-00006",
                                                            "D-00007"}
    assert out["patient_ids"] == ["PT-0001", "PT-0002", "PT-0004"]
    assert out["counts"] == {
        "lots": 1, "batches": 2, "dispenses": 6, "patients": 3,
        "dispenses_by_site": {"SITE-1": 3, "SITE-2": 3},
        "dispenses_by_channel": {"TeleHealthSH": 1, "eRx": 3, "walk_in": 2},
    }


def test_forward_output_keys_match_the_contract(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0001"])
    assert list(out) == ["trace_id", "lot_ids", "unknown_lot_ids", "batches", "dispenses", "patient_ids", "counts"]
    assert set(out["dispenses"][0]) == {"dispense_id", "batch_id", "patient_id", "dispensed_at", "channel"}
    assert list(out["counts"]) == ["lots", "batches", "dispenses", "patients", "dispenses_by_site",
                                   "dispenses_by_channel"]


def test_forward_dispenses_sorted_by_time_then_id(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0001"])
    keys = [(datetime.fromisoformat(d["dispensed_at"]), d["dispense_id"]) for d in out["dispenses"]]
    assert keys == sorted(keys)
    # Instants, not strings: D-00007 (13:00+00:00 = 08:00-05:00) precedes D-00005 (09:00-05:00).
    ids = [d["dispense_id"] for d in out["dispenses"]]
    assert ids.index("D-00007") < ids.index("D-00005")
    # Same instant → dispense ID breaks the tie.
    assert ids.index("D-00003") < ids.index("D-00006")


def test_forward_lists_are_sorted_and_counts_agree(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0002", "LOT-0001", "LOT-0001"])
    assert out["lot_ids"] == ["LOT-0001", "LOT-0002"]
    batch_ids = [b["batch_id"] for b in out["batches"]]
    assert batch_ids == sorted(batch_ids)
    b1 = next(b for b in out["batches"] if b["batch_id"] == "B-00001")
    assert b1["lot_ids"] == ["LOT-0001", "LOT-0002"]
    assert out["patient_ids"] == sorted({d["patient_id"] for d in out["dispenses"]})
    c = out["counts"]
    assert (c["lots"], c["batches"], c["dispenses"], c["patients"]) == (
        len(out["lot_ids"]), len(out["batches"]), len(out["dispenses"]), len(out["patient_ids"]))
    for key in ("dispenses_by_site", "dispenses_by_channel"):
        assert list(c[key]) == sorted(c[key])
        assert all(v > 0 for v in c[key].values())
        assert sum(c[key].values()) == c["dispenses"]


def test_forward_includes_undispensed_batches_without_counting_them(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0002"])
    assert "B-00004" in [b["batch_id"] for b in out["batches"]]
    assert all(d["batch_id"] != "B-00004" for d in out["dispenses"])
    assert "SITE-2" not in out["counts"]["dispenses_by_site"]  # zero → key omitted


def test_forward_skips_missing_records_convention_8(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0002"])
    assert "B-00003" not in [b["batch_id"] for b in out["batches"]]
    assert "D-00004" not in [d["dispense_id"] for d in out["dispenses"]]
    assert "PT-0003" not in out["patient_ids"]

    only_missing = trace_forward(store, registry, ["LOT-0004"])
    assert only_missing["lot_ids"] == ["LOT-0004"]
    assert only_missing["unknown_lot_ids"] == []
    assert only_missing["batches"] == only_missing["dispenses"] == only_missing["patient_ids"] == []


def test_forward_unknown_lots_are_listed_not_fatal(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-9999", "LOT-0001", "LOT-8888"])
    assert "error" not in out
    assert out["unknown_lot_ids"] == ["LOT-8888", "LOT-9999"]
    assert out["lot_ids"] == ["LOT-0001"]
    assert out["counts"]["lots"] == 1
    assert out["patient_ids"] == ["PT-0001", "PT-0002", "PT-0004"]


def test_forward_all_unknown_still_gets_a_trace(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-9999"])
    assert out["trace_id"] == "TR-1"
    assert out["lot_ids"] == [] and out["unknown_lot_ids"] == ["LOT-9999"]
    assert out["counts"]["patients"] == 0
    assert out["counts"]["dispenses_by_site"] == {} and out["counts"]["dispenses_by_channel"] == {}


def test_forward_lot_with_no_batches_is_empty_scope(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0003"])
    assert out["lot_ids"] == ["LOT-0003"] and out["batches"] == [] and out["patient_ids"] == []


@pytest.mark.parametrize("bad", [[], ["LOT-1"], ["lot-0001"], [7], "LOT-0001", None, ["LOT-0001", None]])
def test_forward_malformed_input_is_an_error_output_and_registers_nothing(
        store: Store, registry: TraceRegistry, bad: object) -> None:
    out = trace_forward(store, registry, bad)  # type: ignore[arg-type]
    assert set(out) == {"error"}
    assert out["error"]["code"] == "INVALID_INPUT"
    assert out["error"]["message"]
    assert registry.ids() == []


def test_forward_is_deterministic_apart_from_trace_id(store: Store) -> None:
    a = trace_forward(store, TraceRegistry(), ["LOT-0001", "LOT-0002"])
    b = trace_forward(store, TraceRegistry(), ["LOT-0002", "LOT-0001"])
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_forward_patient_ids_match_the_graph(store: Store, registry: TraceRegistry) -> None:
    """Independent re-derivation from the raw store, to catch a wrong join."""
    out = trace_forward(store, registry, ["LOT-0001"])
    batches = {b.batch_id for b in store.select("batches")
               if "LOT-0001" in b.ingredient_lot_ids and b.record_status == s.RecordStatus.COMPLETE}
    expected = sorted({d.patient_id for d in store.select("dispenses") if d.batch_id in batches})
    assert out["patient_ids"] == expected


# --- trace registry --------------------------------------------------------------------------------------------


def test_each_call_gets_a_new_trace_id_even_for_repeated_input(store: Store, registry: TraceRegistry) -> None:
    ids = [trace_forward(store, registry, ["LOT-0001"])["trace_id"] for _ in range(3)]
    assert ids == ["TR-1", "TR-2", "TR-3"]
    assert registry.ids() == ids


def test_registry_lookup_returns_the_stored_result(store: Store, registry: TraceRegistry) -> None:
    first = trace_forward(store, registry, ["LOT-0001"])
    second = trace_forward(store, registry, ["LOT-0002"])
    assert registry.get("TR-1") == first
    assert registry.get("TR-2") == second
    assert "TR-1" in registry and "TR-3" not in registry
    assert registry.get("TR-3") is None
    assert registry.get("T1") is None


def test_registry_entries_cannot_be_mutated_from_outside(store: Store, registry: TraceRegistry) -> None:
    out = trace_forward(store, registry, ["LOT-0001"])
    out["patient_ids"].append("PT-9999")
    looked_up = registry.get("TR-1")
    assert looked_up is not None
    looked_up["patient_ids"].clear()
    assert registry.get("TR-1")["patient_ids"] == ["PT-0001", "PT-0002", "PT-0004"]


def test_errors_do_not_consume_trace_ids(store: Store, registry: TraceRegistry) -> None:
    trace_forward(store, registry, [])
    assert trace_forward(store, registry, ["LOT-0001"])["trace_id"] == "TR-1"


def test_no_state_is_shared_between_runs(store: Store) -> None:
    run1, run2 = TraceRegistry(), TraceRegistry()
    trace_forward(store, run1, ["LOT-0001"])
    trace_forward(store, run1, ["LOT-0002"])
    out = trace_forward(store, run2, ["LOT-0002"])
    assert out["trace_id"] == "TR-1"
    assert run2.ids() == ["TR-1"]
    assert run1.get("TR-1")["lot_ids"] == ["LOT-0001"]
    assert run2.get("TR-1")["lot_ids"] == ["LOT-0002"]


def test_trace_forward_does_not_write_to_the_store(store: Store, registry: TraceRegistry) -> None:
    before = store.digest()
    trace_forward(store, registry, ["LOT-0001", "LOT-0002", "LOT-9999"])
    trace_backward(store, "D-00001")
    assert store.digest() == before


# --- trace_backward --------------------------------------------------------------------------------------------


def test_backward_complete_record(store: Store) -> None:
    out = trace_backward(store, "D-00001")
    assert out == {
        "dispense_id": "D-00001",
        "patient_id": "PT-0001",
        "batch_id": "B-00001",
        "batch": {
            "site_id": "SITE-1",
            "formula_id": "SHF-002",
            "compounded_at": "2026-10-09T10:15:00-05:00",
            "record_status": "complete",
            "formula_version": "1.0",
            "room_id": "RM-1-1",
            "operator_id": "OP-03",
            "verifier_id": "OP-07",
            "equipment_ids": ["EQ-101", "EQ-104"],
        },
        "ingredient_lots": [
            {"lot_id": "LOT-0001", "ingredient": "lidocaine", "supplier_id": "SUP-B", "received_on": "2026-10-01",
             "status": "released"},
            {"lot_id": "LOT-0002", "ingredient": "menthol", "supplier_id": "SUP-A", "received_on": "2026-09-20",
             "status": "released"},
        ],
    }
    assert list(out) == ["dispense_id", "patient_id", "batch_id", "batch", "ingredient_lots"]


def test_backward_missing_record_is_opaque_convention_8(store: Store) -> None:
    out = trace_backward(store, "D-00004")
    assert out["batch_id"] == "B-00003"
    assert out["patient_id"] == "PT-0003"
    assert out["batch"] == {
        "site_id": "SITE-1", "formula_id": "SHF-007", "compounded_at": "2026-10-12T13:00:00-05:00",
        "record_status": "missing", "formula_version": None, "room_id": None, "operator_id": None,
        "verifier_id": None, "equipment_ids": None,
    }
    assert out["ingredient_lots"] is None
    dumped = json.dumps(out)
    for hidden in ("LOT-0002", "LOT-0004", "OP-04", "RM-1-1", "EQ-102", "Weighing"):
        assert hidden not in dumped


def test_backward_unknown_dispense_is_not_found(store: Store) -> None:
    out = trace_backward(store, "D-99999")
    assert out["error"]["code"] == "NOT_FOUND"
    assert set(out) == {"error"}


@pytest.mark.parametrize("bad", ["D-1", "d-00001", "", None, 5, ["D-00001"]])
def test_backward_malformed_input_is_invalid(store: Store, bad: object) -> None:
    out = trace_backward(store, bad)  # type: ignore[arg-type]
    assert set(out) == {"error"}
    assert out["error"]["code"] == "INVALID_INPUT"


# --- minimum necessary (ADR-0004, Convention 6) ------------------------------------------------------------------


def _all_outputs(store: Store) -> list[dict]:
    reg = TraceRegistry()
    outs = [trace_forward(store, reg, [lot]) for lot in sorted(_fixture_values("lots.jsonl", "lot_id"))]
    outs.append(trace_forward(store, reg, sorted(_fixture_values("lots.jsonl", "lot_id"))))
    outs += [trace_backward(store, d) for d in sorted(_fixture_values("dispenses.jsonl", "dispense_id"))]
    return outs


def test_outputs_carry_patient_ids_only_never_names_or_prescribers(store: Store) -> None:
    names = _fixture_values("patients.jsonl", "name")
    prescribers = _fixture_values("dispenses.jsonl", "prescriber")
    texts = _fixture_values("complaints.jsonl", "text") | _fixture_values("alerts.jsonl", "text")
    outputs = _all_outputs(store)
    assert any("PT-0001" in json.dumps(o) for o in outputs)  # the check below is not vacuous
    for out in outputs:
        dumped = json.dumps(out)
        assert not FORBIDDEN_KEYS & set(_keys(out))
        for secret in names | prescribers | texts:
            assert secret not in dumped
        assert "Fixturename" not in dumped and "Fixtureprescriber" not in dumped


def test_patient_ids_in_outputs_use_the_schema_format(store: Store) -> None:
    from pydantic import TypeAdapter

    adapter = TypeAdapter(s.PatientId)
    for out in _all_outputs(store):
        for pid in out.get("patient_ids", []):
            adapter.validate_python(pid)
