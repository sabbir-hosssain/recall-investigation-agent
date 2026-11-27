"""S2.5: the non-agent baseline (SPEC §9).

Fixture expectations are re-derived from the rows of tests/fixtures/mini/ (graph in tests/test_traces.py) plus the
extra triggers written below; scenario expectations come from the spec labels. Nothing here pins a tuned value.
"""

from __future__ import annotations

import ast
import json
import shutil
import time
from pathlib import Path

import pytest
import yaml

from recall import baseline, tools
from recall.baseline import baseline_packet, run_baseline
from recall.packet import PacketStatus
from recall.store import Store

ROOT = Path(__file__).resolve().parents[1]
MINI = Path(__file__).parent / "fixtures" / "mini"
UNIVERSE = ROOT / "data" / "universe"
SPECS = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "data" / "scenarios").glob("*.yaml"))]

# Extra triggers on top of the mini fixture.
#   A-002: vague (no lot ID anywhere)        A-003: names LOT-0003, which no batch used
#   A-004: lot IDs only in its text, one unknown (LOT-0099), and a complaint reference (C-001 → D-00002)
#   C-002: dispense D-00004, from B-00003 whose record is missing
EXTRA = {
    "alerts.jsonl": [
        {"alert_id": "A-002", "supplier_id": "SUP-B", "ingredient": "lidocaine", "lot_ids": [],
         "received_on": "2026-11-03", "text": "Lidocaine lots received in early October may be affected."},
        {"alert_id": "A-003", "supplier_id": "SUP-B", "ingredient": "lidocaine", "lot_ids": ["LOT-0003"],
         "received_on": "2026-11-04", "text": "Lot LOT-0003 carton labels may be smudged."},
        {"alert_id": "A-004", "supplier_id": "SUP-A", "ingredient": "menthol", "lot_ids": [],
         "received_on": "2026-11-05", "text": "Check LOT-0099 and LOT-0003; see also complaint C-001."},
    ],
    "complaints.jsonl": [
        {"complaint_id": "C-002", "dispense_id": "D-00004", "patient_id": "PT-0003",
         "received_at": "2026-10-20T09:00:00-05:00", "category": "lack_of_effect", "text": "It did not help."},
    ],
}


def _build(directory: Path) -> Path:
    for src in MINI.glob("*.jsonl"):
        shutil.copy(src, directory / src.name)
    for name, rows in EXTRA.items():
        with (directory / name).open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps({**row, "synthetic": True}) + "\n")
    return directory


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> Store:
    return Store.from_dir(_build(tmp_path_factory.mktemp("baseline")))


@pytest.fixture(scope="module")
def universe() -> Store:
    return Store.from_dir(UNIVERSE)


def _trigger(spec: dict) -> str:
    return spec["trigger"].get("alert_id") or spec["trigger"]["complaint_id"]


def _patients_of_lots(directory: Path, lots: set[str]) -> set[str]:
    """Re-derive a forward trace from the fixture rows: complete batches using `lots` → their dispenses' patients."""
    rows = {n: [json.loads(x) for x in (directory / n).read_text().splitlines() if x.strip()]
            for n in ("batches.jsonl", "dispenses.jsonl")}
    batches = {b["batch_id"] for b in rows["batches.jsonl"]
               if b["record_status"] == "complete" and lots & set(b["ingredient_lot_ids"])}
    return {d["patient_id"] for d in rows["dispenses.jsonl"] if d["batch_id"] in batches}


def _action(packet) -> str:
    return packet.submission.recommended_action.action.value


# --- fixed rules on the fixture -------------------------------------------------------------------------------------


def test_explicit_alert_traces_its_lot_and_is_a_recall_candidate(store: Store) -> None:
    packet = baseline_packet("A-001", store=store)
    assert packet.status == PacketStatus.SUBMITTED
    assert packet.affected.lot_ids == ["LOT-0001"]
    assert set(packet.affected.patient_ids) == _patients_of_lots(MINI, {"LOT-0001"})
    assert _action(packet) == "RECALL_CANDIDATE"


def test_complaint_traces_backward_then_forward_over_the_batch_lots(store: Store) -> None:
    result = run_baseline("C-001", store=store)
    tools_called = [c.tool for c in result.trajectory]
    assert tools_called.index("trace_backward") < tools_called.index("trace_forward")
    assert tools_called[-1] == "trace_forward"
    packet = baseline_packet("C-001", store=store)
    # D-00002 → B-00001, whose record lists LOT-0001 and LOT-0002
    assert packet.affected.lot_ids == ["LOT-0001", "LOT-0002"]
    assert set(packet.affected.patient_ids) == _patients_of_lots(MINI, {"LOT-0001", "LOT-0002"})
    assert packet.status == PacketStatus.SUBMITTED
    assert _action(packet) == "RECALL_CANDIDATE"


def test_missing_batch_record_escalates_and_cites_the_record(store: Store) -> None:
    packet = baseline_packet("C-002", store=store)
    assert packet.status == PacketStatus.SUBMITTED
    assert _action(packet) == "ESCALATE_INSUFFICIENT_DATA"
    record_calls = {c.call_id for c in packet.trajectory
                    if c.tool == "get_batch_record" and c.output.get("status") == "missing"}
    assert record_calls and record_calls <= set(packet.submission.recommended_action.citations)


def test_lot_with_no_dispenses_closes_with_empty_scope(store: Store) -> None:
    packet = baseline_packet("A-003", store=store)
    assert packet.status == PacketStatus.SUBMITTED
    assert packet.affected.patient_ids == []
    assert packet.submission.scope_trace_ids  # the empty scope still comes from a trace
    assert _action(packet) == "CLOSE_NO_IMPACT"


def test_vague_alert_has_nothing_to_trace_and_escalates(store: Store) -> None:
    packet = baseline_packet("A-002", store=store)
    assert packet.status == PacketStatus.SUBMITTED
    assert [c.tool for c in packet.trajectory] == ["get_trigger"]
    assert packet.affected.patient_ids == []
    assert _action(packet) != "CLOSE_NO_IMPACT"
    assert _action(packet) == "ESCALATE_INSUFFICIENT_DATA"


def test_ids_in_alert_text_and_referenced_complaints_are_parsed(store: Store) -> None:
    packet = baseline_packet("A-004", store=store)
    assert packet.status == PacketStatus.SUBMITTED  # every claim, including the unknown-lot question, is grounded
    assert ("get_trigger", {"trigger_id": "C-001"}) in [(c.tool, c.input) for c in packet.trajectory]
    # LOT-0003 from the text; LOT-0001 and LOT-0002 via C-001 → D-00002 → B-00001; LOT-0099 is not in the store
    assert packet.affected.lot_ids == ["LOT-0001", "LOT-0002", "LOT-0003"]
    assert any("LOT-0099" in q.question for q in packet.submission.open_questions)


def test_unreadable_trigger_escalates(store: Store) -> None:
    packet = baseline_packet("A-999", store=store)
    assert packet.status == PacketStatus.SUBMITTED
    assert _action(packet) == "ESCALATE_INSUFFICIENT_DATA"


# --- invariants -----------------------------------------------------------------------------------------------------


def test_never_calls_find_lots(store: Store, universe: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    real = tools.run_tool

    def spy(st, registry, name, args):
        called.append(name)
        return real(st, registry, name, args)

    monkeypatch.setattr(tools, "run_tool", spy)
    for trigger in ("A-001", "A-002", "A-003", "A-004", "C-001", "C-002"):
        run_baseline(trigger, store=store)
    for spec in SPECS:
        run_baseline(_trigger(spec), store=universe)
    assert called  # the spy saw the calls, so the check below means something
    assert "find_lots" not in called


def test_source_never_names_find_lots_or_a_model() -> None:
    tree = ast.parse(Path(baseline.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(m.startswith(("recall.agent", "recall.adapters", "anthropic")) for m in imported)
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
    assert "find_lots" not in names | literals


def test_tools_leave_the_store_unchanged(store: Store) -> None:
    before = store.digest()
    for trigger in ("A-001", "A-002", "A-003", "A-004", "C-001", "C-002"):
        run_baseline(trigger, store=store)
    assert store.digest() == before


def test_deterministic(store: Store) -> None:
    def strip(result):
        return result.packet, [(c.call_id, c.tool, c.input, c.output) for c in result.trajectory]

    assert strip(run_baseline("A-004", store=store)) == strip(run_baseline("A-004", store=store))


def test_result_fits_the_scoring_runner_signature(store: Store) -> None:
    result = run_baseline("A-001", client=object(), store=store)
    assert result.steps == 0 and result.usage == {"input_tokens": 0, "output_tokens": 0}
    assert result.registry.ids() == result.packet.scope_trace_ids


# --- scenarios ------------------------------------------------------------------------------------------------------


def test_every_scenario_packet_is_grounded(universe: Store) -> None:
    for spec in SPECS:
        packet = baseline_packet(_trigger(spec), store=universe)
        assert packet.grounding.passed, (spec["scenario_id"], packet.grounding.issues)


@pytest.mark.parametrize("spec", [s for s in SPECS if s["category"] in {"explicit_alert", "complaint_to_lot"}],
                         ids=lambda s: s["scenario_id"])
def test_traceable_scenarios_miss_no_patient(universe: Store, spec: dict) -> None:
    packet = baseline_packet(_trigger(spec), store=universe)
    assert set(spec["expected_affected_patient_ids"]) <= set(packet.affected.patient_ids)


def test_runs_on_all_scenarios_in_under_five_seconds() -> None:
    started = time.perf_counter()
    store = Store.from_dir(UNIVERSE)
    for spec in SPECS:
        baseline_packet(_trigger(spec), store=store)
    assert time.perf_counter() - started < 5.0
