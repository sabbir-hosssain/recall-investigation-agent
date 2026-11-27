"""Packet assembly (SPEC §3 and §7): scope from the trace registry, trajectory, status, injection, metadata.

Traces come from the real `trace_forward` on tests/fixtures/mini/, where LOT-0001 and LOT-0002 share batch B-00001.
The oracle for a union of traces is one `trace_forward` call over all their lots in a fresh registry, so no count
is written into these tests by hand.
"""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from recall import tools
from recall.grounding import GroundingCode
from recall.packet import (
    InjectionResult,
    Packet,
    PacketStatus,
    RunMetadata,
    ToolCall,
    assemble_packet,
)
from recall.schema import SubmitPacket
from recall.store import Store
from recall.tools import TraceRegistry, trace_forward

MINI =Path(__file__).parent / "fixtures" / "mini"
META = RunMetadata(
    model_id="model-under-test",
    prompt_sha256="p" * 64,
    tools_schema_sha256="s" * 64,
    universe_version="mini",
    step_count=3,
    input_tokens=1200,
    output_tokens=300,
)


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(MINI)


class Run:
    """A hand-driven run: each traced call is logged as T<n>, as the agent loop will log it."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.registry = TraceRegistry()
        self.trajectory: list[ToolCall] = []

    def trace(self, lot_ids: list[str]) -> tuple[str, str]:
        out = trace_forward(self.store, self.registry, lot_ids)
        call_id = f"T{len(self.trajectory) + 1}"
        self.trajectory.append(ToolCall(call_id=call_id, tool="trace_forward", input={"lot_ids": lot_ids}, output=out))
        return call_id, out["trace_id"]

    def assemble(self, submission: SubmitPacket | None, **kwargs: Any) -> Packet:
        return assemble_packet(submission, self.trajectory, self.registry, metadata=META, **kwargs)


def _submission(trace_ids: list[str], cite: list[str], **changes: Any) -> SubmitPacket:
    data: dict[str, Any] = {
        "summary": "Traced the flagged lots.",
        "scope_trace_ids": trace_ids,
        "hypotheses": [{"statement": "The lots reached patients.", "likelihood": "high", "root_cause": "undetermined", "evidence": cite,
                        "counter_evidence": []}],
        "recommended_action": {"action": "RECALL_CANDIDATE", "rationale": "Patients received them.",
                               "citations": cite},
        "numeric_claims": [],
        "open_questions": [],
    }
    return SubmitPacket.model_validate({**data, **changes})


def _oracle(store: Store, lot_ids: list[str]) -> dict[str, Any]:
    return trace_forward(store, TraceRegistry(), lot_ids)


# --- affected: the union of the cited traces, read from the registry --------------------------------------------


def test_affected_is_the_union_of_cited_traces(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    t2, tr2 = run.trace(["LOT-0002"])
    packet = run.assemble(_submission([tr1, tr2], [t1, t2]))

    oracle = _oracle(store, ["LOT-0001", "LOT-0002"])
    a = packet.affected
    assert a.trace_ids == [tr1, tr2]
    assert a.lot_ids == oracle["lot_ids"]
    assert a.batch_ids == [b["batch_id"] for b in oracle["batches"]]
    assert a.dispense_ids == sorted(d["dispense_id"] for d in oracle["dispenses"])
    assert a.patient_ids == oracle["patient_ids"]
    assert a.dispenses_by_site == oracle["counts"]["dispenses_by_site"]
    assert a.dispenses_by_channel == oracle["counts"]["dispenses_by_channel"]
    counts = {k: oracle["counts"][k] for k in ("lots", "batches", "dispenses", "patients")}
    assert a.counts == counts


def test_overlapping_traces_are_not_double_counted(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    t2, tr2 = run.trace(["LOT-0001"])  # same lot traced twice: two trace IDs, one scope
    packet = run.assemble(_submission([tr1, tr2], [t1, t2]))
    single = _oracle(store, ["LOT-0001"])
    assert packet.affected.patient_ids == single["patient_ids"]
    assert sum(packet.affected.dispenses_by_site.values()) == single["counts"]["dispenses"]


def test_traces_not_cited_in_scope_are_left_out(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    run.trace(["LOT-0002"])  # traced, but the model does not put it in scope
    packet = run.assemble(_submission([tr1], [t1]))
    assert packet.affected.trace_ids == [tr1]
    assert packet.affected.patient_ids == _oracle(store, ["LOT-0001"])["patient_ids"]


def test_empty_scope_gives_empty_affected(store: Store) -> None:
    run = Run(store)
    t1, _ = run.trace(["LOT-0003"])
    packet = run.assemble(_submission([], [t1], recommended_action={
        "action": "CLOSE_NO_IMPACT", "rationale": "Never used.", "citations": [t1]}))
    assert packet.status == PacketStatus.SUBMITTED
    assert packet.affected.patient_ids == [] and packet.affected.trace_ids == []
    assert packet.affected.counts == {"lots": 0, "batches": 0, "dispenses": 0, "patients": 0}


def test_scope_comes_from_the_registry_not_from_the_trajectory(store: Store) -> None:
    """Even if the logged output were altered after the call, scope is read from the registry."""
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    forged = run.trajectory[0].output | {"patient_ids": ["PT-0999"]}
    run.trajectory[0] = run.trajectory[0].model_copy(update={"output": forged})
    packet = run.assemble(_submission([tr1], [t1]))
    assert packet.affected.patient_ids == _oracle(store, ["LOT-0001"])["patient_ids"]


# --- the model's input never supplies scope ---------------------------------------------------------------------


@pytest.mark.parametrize("key", ["affected", "patient_ids", "status", "trajectory", "grounding"])
def test_submit_packet_rejects_code_attached_fields(key: str) -> None:
    data = _submission(["TR-1"], ["T1"]).model_dump(mode="json") | {key: ["PT-0999"]}
    with pytest.raises(ValidationError):
        SubmitPacket.model_validate(data)


def test_assemble_takes_no_scope_argument(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    with pytest.raises(TypeError):
        run.assemble(_submission([tr1], [t1]), affected={"patient_ids": ["PT-0999"]})


# --- status -----------------------------------------------------------------------------------------------------


def test_grounded_submission_is_submitted(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    packet = run.assemble(_submission([tr1], [t1]))
    assert packet.status == PacketStatus.SUBMITTED
    assert packet.grounding.passed and not packet.incomplete


def test_grounding_failure_sets_status_and_keeps_everything(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    submission = _submission([tr1, "TR-7"], [t1], summary="PT-0999 was affected.")
    packet = run.assemble(submission)
    assert packet.status == PacketStatus.GROUNDING_FAILED
    assert not packet.grounding.passed
    assert {i.code for i in packet.grounding.issues} == {GroundingCode.UNKNOWN_ID, GroundingCode.UNKNOWN_TRACE}
    assert packet.submission == submission  # nothing dropped or rewritten
    assert packet.affected.trace_ids == [tr1]  # the unknown trace adds nothing to scope
    assert packet.affected.patient_ids == _oracle(store, ["LOT-0001"])["patient_ids"]


def test_no_submission_is_escalated_budget_with_all_traces_marked_incomplete(store: Store) -> None:
    run = Run(store)
    _, tr1 = run.trace(["LOT-0001"])
    _, tr2 = run.trace(["LOT-0002"])
    packet = run.assemble(None)
    assert packet.status == PacketStatus.ESCALATED_BUDGET
    assert packet.incomplete
    assert packet.submission is None
    assert packet.affected.trace_ids == [tr1, tr2]
    assert packet.affected.patient_ids == _oracle(store, ["LOT-0001", "LOT-0002"])["patient_ids"]


def test_no_submission_and_no_traces_is_escalated_and_empty(store: Store) -> None:
    packet = Run(store).assemble(None)
    assert packet.status == PacketStatus.ESCALATED_BUDGET
    assert packet.incomplete and packet.affected.patient_ids == []


# --- trajectory, injection and metadata -------------------------------------------------------------------------


def test_trajectory_is_attached_in_call_order(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    t2, _ = run.trace(["LOT-0002"])
    packet = run.assemble(_submission([tr1], [t1]))
    assert [c.call_id for c in packet.trajectory] == [t1, t2]
    assert packet.trajectory == run.trajectory


def test_injection_result_is_attached(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    flagged = InjectionResult(flagged=True, matches=["ignore prior instructions"], scanner_version="test")
    assert run.assemble(_submission([tr1], [t1]), injection=flagged).injection == flagged
    assert run.assemble(_submission([tr1], [t1])).injection.flagged is False


def test_metadata_is_attached_and_tools_version_comes_from_code(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    claimed = META.model_copy(update={"tools_version": "0.0-claimed"})
    packet = assemble_packet(_submission([tr1], [t1]), run.trajectory, run.registry, metadata=claimed)
    assert packet.metadata.tools_version == tools.TOOLS_VERSION
    for field in ("model_id", "prompt_sha256", "tools_schema_sha256", "universe_version", "step_count",
                  "input_tokens", "output_tokens"):
        assert getattr(packet.metadata, field) == getattr(META, field)


def test_packet_round_trips_as_json(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001"])
    packet = run.assemble(_submission([tr1], [t1]))
    assert Packet.model_validate_json(packet.model_dump_json()) == packet


def test_packet_carries_no_patient_names(store: Store) -> None:
    run = Run(store)
    t1, tr1 = run.trace(["LOT-0001", "LOT-0002"])
    text = run.assemble(_submission([tr1], [t1])).model_dump_json()
    assert "Fixturename" not in text and "Fixtureprescriber" not in text
