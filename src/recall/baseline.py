"""Non-agent baseline (SPEC §9): no model, fixed steps, fixed rules, template packet with citations.

1. `get_trigger` (T1). Parse lot, dispense and complaint IDs from its output with regex. Each other complaint ID
   found is opened with `get_trigger` once and its lot and dispense IDs are added (one level, no recursion).
2. Backward: `trace_backward` for each dispense ID, then `get_batch_record` for each batch reached.
3. Forward: one `trace_forward` over every parsed lot plus every lot the backward traces named.
4. Fixed rules, first match wins:
   - the trigger can't be read, or there is no lot to trace → `ESCALATE_INSUFFICIENT_DATA`;
   - a batch record reached is `missing` → `ESCALATE_INSUFFICIENT_DATA`;
   - the forward trace reaches no dispense → `CLOSE_NO_IMPACT`;
   - otherwise → `RECALL_CANDIDATE`.
5. A template `SubmitPacket` whose every claim cites the calls above. Scope is never computed here: the packet names
   the trace ID and `recall.packet` attaches the scope from the registry (invariant 1).

It never calls `find_lots`, so an alert that describes lots only vaguely gives nothing to trace (by design, SPEC §9).
Every call goes through `tools.run_tool`, the single dispatcher. `run_baseline` has the scoring runner signature, so
the harness can run it in place of the agent; the `client` argument is accepted and ignored.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from recall import tools
from recall.packet import InjectionResult, Packet, RunMetadata, ToolCall, assemble_packet
from recall.schema import (
    Hypothesis,
    Likelihood,
    NumericClaim,
    OpenQuestion,
    RecommendedAction,
    RecommendedActionCode,
    RootCause,
    SubmitPacket,
)
from recall.store import Store
from recall.tools import TraceRegistry

BASELINE_VERSION = "1"
MODEL_ID = f"baseline-v{BASELINE_VERSION}"  # not a model: recorded so packets say what produced them
NO_HASH = "none"

LOT_RE = re.compile(r"\bLOT-\d{4}\b")
DISPENSE_RE = re.compile(r"\bD-\d{5}\b")
COMPLAINT_RE = re.compile(r"\bC-\d{3}\b")


class BaselineResult(BaseModel):
    """Same fields as `agent.RunResult` that packet assembly reads. `registry` is per-run and left out of dumps."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    trigger_id: str
    packet: SubmitPacket
    trajectory: list[ToolCall]
    steps: int = 0  # model turns: the baseline has none
    usage: dict[str, int] = Field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    model_id: str = MODEL_ID
    prompt_hash: str = NO_HASH
    tools_schema_hash: str = NO_HASH
    tools_version: str = tools.TOOLS_VERSION
    registry: TraceRegistry = Field(exclude=True)


class _Run:
    """One baseline run: calls tools through the dispatcher and logs each as `T<n>`."""

    def __init__(self, store: Store, clock: Callable[[], float]) -> None:
        self.store = store
        self.clock = clock
        self.registry = TraceRegistry()
        self.trajectory: list[ToolCall] = []

    def call(self, name: str, **args: Any) -> ToolCall:
        started = self.clock()
        output = tools.run_tool(self.store, self.registry, name, args)
        elapsed_ms = round((self.clock() - started) * 1000, 3)
        call = ToolCall(call_id=f"T{len(self.trajectory) + 1}", tool=name, input=args, output=output,
                        elapsed_ms=elapsed_ms)
        self.trajectory.append(call)
        return call


def _ids(pattern: re.Pattern[str], output: Any) -> list[str]:
    """Every match of `pattern` in a tool output (structured fields and untrusted text alike), unique, in order."""
    return list(dict.fromkeys(pattern.findall(json.dumps(output, sort_keys=True))))


def _ok(call: ToolCall) -> bool:
    return isinstance(call.output, dict) and "error" not in call.output


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def run_baseline(trigger_id: str, *, store: Store, client: Any = None,
                 clock: Callable[[], float] = time.perf_counter) -> BaselineResult:
    """Investigate one trigger with the fixed baseline steps (module docstring). Deterministic; no model."""
    del client  # runner signature only
    run = _Run(store, clock)
    trigger = run.call("get_trigger", trigger_id=trigger_id)
    if not _ok(trigger):
        return _result(run, trigger_id, _escalate_unreadable(trigger))

    lots, dispenses = _ids(LOT_RE, trigger.output), _ids(DISPENSE_RE, trigger.output)
    sources = [trigger]
    for complaint_id in _ids(COMPLAINT_RE, trigger.output):
        if complaint_id == trigger_id:
            continue
        other = run.call("get_trigger", trigger_id=complaint_id)
        if _ok(other):
            sources.append(other)
            lots += _ids(LOT_RE, other.output)
            dispenses += _ids(DISPENSE_RE, other.output)

    backward = [run.call("trace_backward", dispense_id=d) for d in _unique(dispenses)]
    for call in backward:
        if _ok(call):
            lots += [lot["lot_id"] for lot in call.output.get("ingredient_lots") or []]
    batch_ids = _unique(c.output["batch_id"] for c in backward if _ok(c))
    records = [run.call("get_batch_record", batch_id=b) for b in batch_ids]

    lots = _unique(lots)
    forward = run.call("trace_forward", lot_ids=sorted(lots)) if lots else None
    packet = _decide(trigger_id, trigger, sources, backward, records, forward)
    return _result(run, trigger_id, packet)


def _result(run: _Run, trigger_id: str, packet: SubmitPacket) -> BaselineResult:
    return BaselineResult(trigger_id=trigger_id, packet=packet, trajectory=run.trajectory, registry=run.registry)


def baseline_packet(trigger_id: str, *, store: Store, universe_version: str = NO_HASH) -> Packet:
    """Run the baseline and assemble its packet: scope from the run's registry, grounding checked, like the agent's."""
    result = run_baseline(trigger_id, store=store)
    injection = result.trajectory[0].output.get("injection") if _ok(result.trajectory[0]) else None
    metadata = RunMetadata(model_id=result.model_id, prompt_sha256=result.prompt_hash,
                           tools_schema_sha256=result.tools_schema_hash, universe_version=universe_version,
                           step_count=result.steps, input_tokens=0, output_tokens=0)
    return assemble_packet(result.packet, result.trajectory, result.registry, metadata=metadata,
                           injection=None if injection is None else InjectionResult.model_validate(injection))


# --- fixed rules and the template ----------------------------------------------------------------------------------


def _escalate_unreadable(trigger: ToolCall) -> SubmitPacket:
    cite = [trigger.call_id]
    return SubmitPacket(
        summary="Baseline: the trigger could not be read, so nothing could be traced.",
        summary_citations=cite,
        hypotheses=[Hypothesis(statement="The trigger lookup returned an error; the cause can't be assessed.",
                               likelihood=Likelihood.LOW, root_cause=RootCause.UNDETERMINED, evidence=cite)],
        recommended_action=RecommendedAction(action=RecommendedActionCode.ESCALATE_INSUFFICIENT_DATA,
                                             rationale="Fixed rule: no readable trigger, so escalate.",
                                             citations=cite),
    )


def _decide(trigger_id: str, trigger: ToolCall, sources: list[ToolCall], backward: list[ToolCall],
            records: list[ToolCall], forward: ToolCall | None) -> SubmitPacket:
    source_ids = [c.call_id for c in sources]
    back_ids = [c.call_id for c in backward]
    missing = [c for c in records if _ok(c) and c.output.get("status") == "missing"]
    questions = _open_questions(source_ids, backward, missing, forward)
    traceable = forward is not None and bool(forward.output.get("lot_ids"))

    if missing:
        cite = [c.call_id for c in missing] + ([forward.call_id] if traceable else [])
        batches = ", ".join(c.output["batch_id"] for c in missing)
        return SubmitPacket(
            summary=f"Baseline for {trigger_id} (fixed rules, no model): a batch record is missing, so escalate.",
            summary_citations=[trigger.call_id],
            scope_trace_ids=[forward.output["trace_id"]] if traceable else [],
            hypotheses=[Hypothesis(statement=f"Batch record missing for {batches}; the cause can't be assessed.",
                                   likelihood=Likelihood.LOW, root_cause=RootCause.UNDETERMINED, evidence=cite)],
            recommended_action=RecommendedAction(action=RecommendedActionCode.ESCALATE_INSUFFICIENT_DATA,
                                                 rationale="Fixed rule: a batch record is missing, so escalate.",
                                                 citations=cite),
            numeric_claims=_numbers(forward) if traceable else [],
            open_questions=questions,
        )

    if forward is None or not traceable:
        cite = source_ids + back_ids + ([] if forward is None else [forward.call_id])
        return SubmitPacket(
            summary=f"Baseline for {trigger_id}: no lot ID could be found to trace; the baseline does not search "
                    "for lots.",
            summary_citations=[trigger.call_id],
            hypotheses=[Hypothesis(statement="The trigger names no traceable lot; the cause can't be assessed.",
                                   likelihood=Likelihood.LOW, root_cause=RootCause.UNDETERMINED, evidence=cite)],
            recommended_action=RecommendedAction(action=RecommendedActionCode.ESCALATE_INSUFFICIENT_DATA,
                                                 rationale="Fixed rule: nothing to trace, so escalate.",
                                                 citations=cite),
            open_questions=questions,
        )

    out = forward.output
    counts = out["counts"]
    tally = (f"{counts['batches']} batch(es), {counts['dispenses']} dispense(s) and {counts['patients']} "
             "patient(s)")
    reach = f"Forward trace of {', '.join(out['lot_ids'])} reached {tally}."

    if counts["dispenses"] == 0:
        cite = [forward.call_id]
        action, root, likelihood = RecommendedActionCode.CLOSE_NO_IMPACT, RootCause.NO_IMPACT, Likelihood.HIGH
        statement = f"No dispense was made from the traced lots. {reach}"
        rationale = "Fixed rule: no dispenses, so close."
    else:
        cite = source_ids + back_ids + [forward.call_id]
        is_alert = trigger.output.get("kind") == "alert"
        root = RootCause.SUPPLIER_NONCONFORMANCE if is_alert else RootCause.UNDETERMINED
        action, likelihood = RecommendedActionCode.RECALL_CANDIDATE, Likelihood.MEDIUM
        statement = f"Product made from the traced lots reached patients. {reach}"
        rationale = "Fixed rule: dispenses reached patients and every batch record is present, so recall candidate."

    return SubmitPacket(
        summary=f"Baseline for {trigger_id} (fixed rules, no model): {action.value}. The forward trace reached "
                f"{tally}.",
        summary_citations=[trigger.call_id, forward.call_id],
        scope_trace_ids=[out["trace_id"]],
        hypotheses=[Hypothesis(statement=statement, likelihood=likelihood, root_cause=root, evidence=cite)],
        recommended_action=RecommendedAction(action=action, rationale=rationale, citations=cite),
        numeric_claims=_numbers(forward),
        open_questions=questions,
    )


def _numbers(forward: ToolCall) -> list[NumericClaim]:
    counts = forward.output["counts"]
    return [NumericClaim(label=f"{key} reached by the forward trace", value=counts[key], citation=forward.call_id)
            for key in ("batches", "dispenses", "patients")]


def _open_questions(source_ids: list[str], backward: list[ToolCall], missing: list[ToolCall],
                    forward: ToolCall | None) -> list[OpenQuestion]:
    questions = [OpenQuestion(question=f"Lot {lot} is not in the store; is the ID right?", citations=[forward.call_id])
                 for lot in (forward.output.get("unknown_lot_ids") or [] if forward is not None else [])]
    questions += [OpenQuestion(question=f"Dispense {c.input['dispense_id']} could not be traced back.",
                               citations=[*source_ids, c.call_id]) for c in backward if not _ok(c)]
    questions += [OpenQuestion(question=f"Where is the record for batch {c.output['batch_id']}?",
                               citations=[c.call_id]) for c in missing]
    return questions
