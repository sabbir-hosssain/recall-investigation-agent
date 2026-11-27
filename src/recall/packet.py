"""Packet assembly (SPEC §3 and §7): everything around the model's `submit_packet` input is attached here, by code.

`assemble_packet` takes the model's `SubmitPacket` (or `None` when the loop ended without one), the run's
trajectory and trace registry, the injection result and run metadata. It attaches:

- `affected`: the union of the traces the packet cites in `scope_trace_ids`, read from the registry (invariant 1).
  Without a submission (`ESCALATED_BUDGET`) it is the union of every trace in the registry, marked incomplete.
  There is no argument through which a caller or the model can pass a scope.
- `trajectory`, `injection`, `metadata` (with `TOOLS_VERSION` set from `recall.tools`, not from the caller).
- `grounding` (SPEC §7 checks 1–5) and `status`: `ESCALATED_BUDGET` without a submission, else `GROUNDING_FAILED`
  if any check fails, else `SUBMITTED`. A failing packet keeps all its content; nothing is hidden.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from recall.grounding import GroundingReport, check_grounding
from recall.schema import SubmitPacket, ToolCallId, TraceId
from recall.tools import TOOLS_VERSION, TraceRegistry


class PacketStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    ESCALATED_BUDGET = "ESCALATED_BUDGET"
    GROUNDING_FAILED = "GROUNDING_FAILED"


class _Part(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolCall(_Part):
    """One logged tool call (`T<n>`), as the agent loop records it."""

    call_id: ToolCallId
    tool: str
    input: dict[str, Any]
    output: Any
    elapsed_ms: float | None = None


class InjectionResult(_Part):
    """Result of the injection scan on the trigger's untrusted text (the `get_trigger` shape in docs/TOOLS.md)."""

    flagged: bool = False
    matches: list[Any] = Field(default_factory=list)
    scanner_version: str = "none"


class RunMetadata(_Part):
    model_id: str
    prompt_sha256: str
    tools_schema_sha256: str
    tools_version: str = TOOLS_VERSION
    universe_version: str
    step_count: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class Affected(_Part):
    """The affected scope: union of traces from the registry. Patients are IDs only."""

    trace_ids: list[TraceId]
    lot_ids: list[str]
    batch_ids: list[str]
    dispense_ids: list[str]
    patient_ids: list[str]
    dispenses_by_site: dict[str, int]
    dispenses_by_channel: dict[str, int]
    counts: dict[str, int]


class Packet(_Part):
    status: PacketStatus
    incomplete: bool
    submission: SubmitPacket | None
    affected: Affected
    grounding: GroundingReport
    trajectory: list[ToolCall]
    injection: InjectionResult
    metadata: RunMetadata


def assemble_packet(
    submission: SubmitPacket | None,
    trajectory: Sequence[ToolCall],
    registry: TraceRegistry,
    *,
    metadata: RunMetadata,
    injection: InjectionResult | None = None,
) -> Packet:
    """Build the packet. Scope comes only from `registry`; see the module docstring for the rules."""
    if submission is None:
        affected = affected_from_registry(registry, registry.ids())
        grounding = GroundingReport(issues=[])
        status = PacketStatus.ESCALATED_BUDGET
    else:
        affected = affected_from_registry(registry, submission.scope_trace_ids)
        outputs = {call.call_id: call.output for call in trajectory}
        grounding = check_grounding(submission, outputs, registry)
        status = PacketStatus.SUBMITTED if grounding.passed else PacketStatus.GROUNDING_FAILED
    return Packet(
        status=status,
        incomplete=submission is None,
        submission=submission,
        affected=affected,
        grounding=grounding,
        trajectory=list(trajectory),
        injection=injection or InjectionResult(),
        metadata=metadata.model_copy(update={"tools_version": TOOLS_VERSION}),
    )


def affected_from_registry(registry: TraceRegistry, trace_ids: Iterable[str]) -> Affected:
    """Union of the named traces. IDs not in the registry add nothing (grounding check 5 reports them)."""
    found = [(tid, trace) for tid in dict.fromkeys(trace_ids) if (trace := registry.get(tid)) is not None]
    lots: set[str] = set()
    site_of: dict[str, str] = {}
    dispenses: dict[str, dict[str, Any]] = {}
    for _, trace in found:
        lots.update(trace["lot_ids"])
        site_of.update({b["batch_id"]: b["site_id"] for b in trace["batches"]})
        dispenses.update({d["dispense_id"]: d for d in trace["dispenses"]})
    patients = sorted({d["patient_id"] for d in dispenses.values()})
    return Affected(
        trace_ids=[tid for tid, _ in found],
        lot_ids=sorted(lots),
        batch_ids=sorted(site_of),
        dispense_ids=sorted(dispenses),
        patient_ids=patients,
        dispenses_by_site=_sorted_counts(site_of[d["batch_id"]] for d in dispenses.values()),
        dispenses_by_channel=_sorted_counts(d["channel"] for d in dispenses.values()),
        counts={"lots": len(lots), "batches": len(site_of), "dispenses": len(dispenses), "patients": len(patients)},
    )


def _sorted_counts(keys: Iterable[str]) -> dict[str, int]:
    counts = Counter(keys)
    return {k: counts[k] for k in sorted(counts)}
