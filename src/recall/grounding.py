"""Deterministic grounding checker (SPEC §7, checks 1–5).

Input: the model's `SubmitPacket`, this run's tool outputs keyed by call ID (`T1`, `T2`, …) and the run's trace IDs.
Output: a `GroundingReport` listing every failure. The checker never stops at the first failure and never repairs
the packet; the caller decides the status (`GROUNDING_FAILED`) and shows the report.

1. Every hypothesis has at least one `evidence` citation; the recommended action has at least one citation.
2. Every cited call ID (evidence, counter-evidence, action citations, numeric citations) is in the trajectory.
3. Every entity ID (`schema.GROUNDED_ID_PATTERN`) in a text field appears in the output of at least one call the
   packet cites anywhere, outside `get_trigger`'s `untrusted_text`. Error outputs ground nothing. Otherwise
   `UNKNOWN_ID`.
4. Every numeric claim's value equals a number in its own cited call's output (normalised as a decimal; booleans and
   digits inside strings are not numbers). Error outputs hold no numbers.
5. Every `scope_trace_id` is in the run's trace registry.
"""

from __future__ import annotations

import math
from collections.abc import Container, Iterator, Mapping
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, computed_field

from recall.schema import GROUNDED_ID_PATTERN, SubmitPacket


class GroundingCode(StrEnum):
    UNCITED_CLAIM = "UNCITED_CLAIM"  # check 1
    UNKNOWN_CITATION = "UNKNOWN_CITATION"  # check 2
    UNKNOWN_ID = "UNKNOWN_ID"  # check 3
    UNMATCHED_NUMBER = "UNMATCHED_NUMBER"  # check 4
    UNKNOWN_TRACE = "UNKNOWN_TRACE"  # check 5


RULE_OF: dict[GroundingCode, int] = {code: n for n, code in enumerate(GroundingCode, start=1)}


class GroundingIssue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    rule: int
    code: GroundingCode
    location: str  # e.g. "hypotheses[0].evidence"
    detail: str


class GroundingReport(BaseModel):
    # `passed` and `counts` are computed: on load they are recomputed from `issues`, never taken from the input.
    model_config = ConfigDict(frozen=True, extra="ignore")
    issues: list[GroundingIssue]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def passed(self) -> bool:
        return not self.issues

    @computed_field  # type: ignore[prop-decorator]
    @property
    def counts(self) -> dict[str, int]:
        """Issues per code, every code listed (zeros included), for the scoring gates."""
        return {code.value: sum(i.code == code for i in self.issues) for code in GroundingCode}


def _issue(code: GroundingCode, location: str, detail: str) -> GroundingIssue:
    return GroundingIssue(rule=RULE_OF[code], code=code, location=location, detail=detail)


def check_grounding(
    packet: SubmitPacket, outputs: Mapping[str, Any], trace_ids: Container[str]
) -> GroundingReport:
    """Run checks 1–5 on `packet` against this run's call outputs and trace IDs."""
    issues = [
        *_check_citations_present(packet),
        *_check_citations_known(packet, outputs),
        *_check_entity_ids(packet, outputs),
        *_check_numbers(packet, outputs),
        *_check_traces(packet, trace_ids),
    ]
    return GroundingReport(issues=issues)


# --- check 1 ----------------------------------------------------------------------------------------------------


def _check_citations_present(packet: SubmitPacket) -> Iterator[GroundingIssue]:
    for n, hyp in enumerate(packet.hypotheses):
        if not hyp.evidence:
            yield _issue(GroundingCode.UNCITED_CLAIM, f"hypotheses[{n}].evidence", "hypothesis cites no evidence")
    if not packet.recommended_action.citations:
        yield _issue(GroundingCode.UNCITED_CLAIM, "recommended_action.citations", "rationale cites no tool call")


# --- check 2 ----------------------------------------------------------------------------------------------------


def _citations(packet: SubmitPacket) -> Iterator[tuple[str, str]]:
    """(location, call ID) for every citation in the packet."""
    yield from (("summary_citations", c) for c in packet.summary_citations)
    for n, hyp in enumerate(packet.hypotheses):
        yield from ((f"hypotheses[{n}].evidence", c) for c in hyp.evidence)
        yield from ((f"hypotheses[{n}].counter_evidence", c) for c in hyp.counter_evidence)
    yield from (("recommended_action.citations", c) for c in packet.recommended_action.citations)
    yield from ((f"numeric_claims[{n}].citation", c.citation) for n, c in enumerate(packet.numeric_claims))
    for n, question in enumerate(packet.open_questions):
        yield from ((f"open_questions[{n}].citations", c) for c in question.citations)


def _check_citations_known(packet: SubmitPacket, outputs: Mapping[str, Any]) -> Iterator[GroundingIssue]:
    for location, call_id in _citations(packet):
        if call_id not in outputs:
            yield _issue(GroundingCode.UNKNOWN_CITATION, location, f"{call_id} is not in this run's trajectory")


# --- check 3 ----------------------------------------------------------------------------------------------------


def _text_fields(packet: SubmitPacket) -> Iterator[tuple[str, str]]:
    yield "summary", packet.summary
    for n, hyp in enumerate(packet.hypotheses):
        yield f"hypotheses[{n}].statement", hyp.statement
    yield "recommended_action.rationale", packet.recommended_action.rationale
    for n, claim in enumerate(packet.numeric_claims):
        yield f"numeric_claims[{n}].label", claim.label
    for n, question in enumerate(packet.open_questions):
        yield f"open_questions[{n}].question", question.question


def _is_error(output: Any) -> bool:
    return isinstance(output, dict) and "error" in output


UNTRUSTED_KEY = "untrusted_text"  # get_trigger's wrapper for the alert or complaint text (docs/TOOLS.md)


def _ids_in(output: Any) -> set[str]:
    """IDs in the output's string keys and values, scanned as text (not as escaped JSON, where `\\n` hides `\\b`).

    The `untrusted_text` subtree is skipped: an ID quoted there was written by whoever sent the alert or complaint,
    so it is not evidence the entity exists. Structured trigger fields (`lot_ids`, `patient_id`, …) still count.
    """
    if _is_error(output):
        return set()
    return {entity_id for text in _strings_in(output) for entity_id in GROUNDED_ID_PATTERN.findall(text)}


def _strings_in(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == UNTRUSTED_KEY:
                continue
            yield from _strings_in(key)
            yield from _strings_in(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _strings_in(value)


def _check_entity_ids(packet: SubmitPacket, outputs: Mapping[str, Any]) -> Iterator[GroundingIssue]:
    cited = {call_id for _, call_id in _citations(packet) if call_id in outputs}
    grounded: set[str] = set().union(*(_ids_in(outputs[c]) for c in cited))
    for location, text in _text_fields(packet):
        for entity_id in dict.fromkeys(GROUNDED_ID_PATTERN.findall(text)):
            if entity_id not in grounded:
                yield _issue(GroundingCode.UNKNOWN_ID, location, f"{entity_id} is in no cited tool output")


# --- check 4 ----------------------------------------------------------------------------------------------------


def _numbers_in(node: Any) -> Iterator[Decimal]:
    if isinstance(node, bool):
        return
    if isinstance(node, int | float):
        if isinstance(node, int) or math.isfinite(node):
            yield _normalise(node)
    elif isinstance(node, dict):
        for value in node.values():
            yield from _numbers_in(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _numbers_in(value)


def _normalise(value: float) -> Decimal:
    """2, 2.0 and 2.00 compare equal; 91.5 and 91.49 do not. `repr` gives the shortest exact float text."""
    return Decimal(repr(value)).normalize()


def _check_numbers(packet: SubmitPacket, outputs: Mapping[str, Any]) -> Iterator[GroundingIssue]:
    for n, claim in enumerate(packet.numeric_claims):
        location = f"numeric_claims[{n}].value"
        output = outputs.get(claim.citation)
        found = set() if output is None or _is_error(output) else set(_numbers_in(output))
        if not math.isfinite(claim.value) or _normalise(claim.value) not in found:
            yield _issue(GroundingCode.UNMATCHED_NUMBER, location,
                         f"{claim.value!r} ({claim.label}) is not in the output of {claim.citation}")


# --- check 5 ----------------------------------------------------------------------------------------------------


def _check_traces(packet: SubmitPacket, trace_ids: Container[str]) -> Iterator[GroundingIssue]:
    for n, trace_id in enumerate(packet.scope_trace_ids):
        if trace_id not in trace_ids:
            yield _issue(GroundingCode.UNKNOWN_TRACE, f"scope_trace_ids[{n}]", f"{trace_id} is not in the registry")
