"""Grounding checker (SPEC §7, checks 1–5): one failing and one passing fixture per rule.

The passing fixture is the `submit_packet` example in docs/TOOLS.md, run against a trajectory built from the
TOOLS.md example outputs (T1 get_trigger, T2 trace_forward, T3 get_coa, T4 find_related_complaints). Each failing
fixture changes one thing in that packet or trajectory.
"""

from typing import Any

import pytest

from recall.grounding import GroundingCode, GroundingReport, check_grounding
from recall.schema import SubmitPacket

T1_TRIGGER = {
    "trigger_id": "A-001",
    "kind": "alert",
    "supplier_id": "SUP-B",
    "ingredient": "lidocaine",
    "lot_ids": ["LOT-0007"],
    "received_on": "2026-11-02",
    "untrusted_text": {"notice": "Untrusted text.", "text": "Lot LOT-0007 of lidocaine may show low assay."},
    "injection": {"flagged": False, "matches": [], "scanner_version": "none"},
}
T2_TRACE = {
    "trace_id": "TR-1",
    "lot_ids": ["LOT-0007"],
    "unknown_lot_ids": [],
    "batches": [
        {"batch_id": "B-00012", "site_id": "SITE-1", "formula_id": "SHF-002",
         "compounded_at": "2026-10-09T10:15:00-05:00", "lot_ids": ["LOT-0007"]},
        {"batch_id": "B-00015", "site_id": "SITE-2", "formula_id": "SHF-005",
         "compounded_at": "2026-10-14T09:40:00-05:00", "lot_ids": ["LOT-0007"]},
    ],
    "dispenses": [
        {"dispense_id": "D-00031", "batch_id": "B-00012", "patient_id": "PT-0012",
         "dispensed_at": "2026-10-10T14:02:00-05:00", "channel": "walk_in"},
        {"dispense_id": "D-00032", "batch_id": "B-00012", "patient_id": "PT-0040",
         "dispensed_at": "2026-10-11T11:30:00-05:00", "channel": "TeleHealthSH"},
        {"dispense_id": "D-00047", "batch_id": "B-00015", "patient_id": "PT-0012",
         "dispensed_at": "2026-10-16T16:45:00-05:00", "channel": "eRx"},
    ],
    "patient_ids": ["PT-0012", "PT-0040"],
    "counts": {"lots": 1, "batches": 2, "dispenses": 3, "patients": 2,
               "dispenses_by_site": {"SITE-1": 2, "SITE-2": 1},
               "dispenses_by_channel": {"TeleHealthSH": 1, "eRx": 1, "walk_in": 1}},
}
T3_COA = {"lot_id": "LOT-0007", "ingredient": "lidocaine", "supplier_id": "SUP-B", "status": "released",
          "assay_pct": 91.5, "identity_pass": True, "notes": "Assay below the supplier's usual range."}
T4_COMPLAINTS = {
    "complaints": [{"complaint_id": "C-004", "dispense_id": "D-00032", "batch_id": "B-00012", "patient_id": "PT-0040",
                    "received_at": "2026-10-18T09:12:00-05:00", "category": "lack_of_effect"}],
    "count": 1,
}
T5_ENV_UNCITED = {"room_id": "RM-1-1", "from": "2026-10-05", "to": "2026-10-12", "readings": [],
                  "excursion_reading_ids": [], "count": 0}
T6_ERROR = {"error": {"code": "NOT_FOUND", "message": "No dispense D-00099 for PT-0099 in RM-2-4."}}

OUTPUTS: dict[str, Any] = {"T1": T1_TRIGGER, "T2": T2_TRACE, "T3": T3_COA, "T4": T4_COMPLAINTS,
                           "T5": T5_ENV_UNCITED, "T6": T6_ERROR}
TRACES = {"TR-1"}

EXAMPLE: dict[str, Any] = {
    "summary": "Supplier Beta flagged LOT-0007 (lidocaine) for low assay. The trace found 2 batches and 2 patients "
               "across 2 sites. The COA confirms an assay of 91.5%. One related complaint (lack of effect) fits the lot.",
    "scope_trace_ids": ["TR-1"],
    "hypotheses": [
        {"statement": "Low lidocaine assay in LOT-0007 reduced potency of B-00012 and B-00015.", "likelihood": "high", "root_cause": "ingredient_potency",
         "evidence": ["T3", "T4"], "counter_evidence": []}
    ],
    "recommended_action": {"action": "RECALL_CANDIDATE",
                           "rationale": "A sub-potent lot reached 2 patients and one lack-of-effect complaint matches it.",
                           "citations": ["T2", "T3", "T4"]},
    "numeric_claims": [
        {"label": "affected patients", "value": 2, "citation": "T2"},
        {"label": "assay_pct of LOT-0007", "value": 91.5, "citation": "T3"},
    ],
    "open_questions": [{"question": "Did any other lot from the same Supplier Beta shipment go into use?", "citations": []}],
}


def _packet(**changes: Any) -> SubmitPacket:
    return SubmitPacket.model_validate({**EXAMPLE, **changes})


def _hyp(**changes: Any) -> list[dict[str, Any]]:
    return [{**EXAMPLE["hypotheses"][0], **changes}]


def _action(**changes: Any) -> dict[str, Any]:
    return {**EXAMPLE["recommended_action"], **changes}


def _check(packet: SubmitPacket, outputs: dict[str, Any] | None = None) -> GroundingReport:
    return check_grounding(packet, OUTPUTS if outputs is None else outputs, TRACES)


def _codes(report: GroundingReport) -> set[GroundingCode]:
    return {issue.code for issue in report.issues}


# --- the documented example is grounded --------------------------------------------------------------------------


def test_tools_md_example_passes_every_rule() -> None:
    report = _check(_packet())
    assert report.passed, report.issues
    assert report.issues == []


# --- rule 1: every hypothesis and the rationale carry at least one citation -------------------------------------


def test_rule1_passing_every_claim_cited() -> None:
    assert GroundingCode.UNCITED_CLAIM not in _codes(_check(_packet()))


@pytest.mark.parametrize(
    "changes",
    [
        {"hypotheses": _hyp(evidence=[])},
        {"hypotheses": _hyp(evidence=[], counter_evidence=["T2"])},  # counter-evidence is not support
        {"recommended_action": _action(citations=[])},
    ],
    ids=["hypothesis-no-evidence", "hypothesis-only-counter-evidence", "rationale-no-citation"],
)
def test_rule1_failing_uncited_claim(changes: dict[str, Any]) -> None:
    report = _check(_packet(**changes))
    assert not report.passed
    assert [i.rule for i in report.issues if i.code == GroundingCode.UNCITED_CLAIM] == [1]


# --- rule 2: every cited ID exists in this run's trajectory -----------------------------------------------------


def test_rule2_passing_all_citations_in_trajectory() -> None:
    assert GroundingCode.UNKNOWN_CITATION not in _codes(_check(_packet()))


@pytest.mark.parametrize(
    "changes",
    [
        {"hypotheses": _hyp(evidence=["T3", "T9"])},
        {"hypotheses": _hyp(counter_evidence=["T9"])},
        {"recommended_action": _action(citations=["T2", "T9"])},
        {"numeric_claims": [{"label": "affected patients", "value": 2, "citation": "T9"}]},
    ],
    ids=["evidence", "counter-evidence", "action-citation", "numeric-citation"],
)
def test_rule2_failing_citation_not_in_trajectory(changes: dict[str, Any]) -> None:
    report = _check(_packet(**changes))
    assert not report.passed
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_CITATION]
    assert unknown and all(i.rule == 2 and "T9" in i.detail for i in unknown)


# --- rule 3: every entity ID in a text field appears in a cited tool call's output ------------------------------


def test_rule3_passing_ids_found_in_cited_outputs() -> None:
    packet = _packet(open_questions=[{"question": "Was D-00047 for PT-0012 the only eRx dispense?"},
                                     {"question": "Any more on C-004?"}])
    assert GroundingCode.UNKNOWN_ID not in _codes(_check(packet))


def test_rule3_open_question_grounded_by_its_own_citation() -> None:
    packet = _packet(open_questions=[{"question": "Check room RM-1-1.", "citations": ["T5"]}])
    assert GroundingCode.UNKNOWN_ID not in _codes(_check(packet))


def test_rule3_summary_grounded_by_its_own_citation() -> None:
    packet = _packet(summary="Check room RM-1-1.", summary_citations=["T5"])
    assert GroundingCode.UNKNOWN_ID not in _codes(_check(packet))
    assert GroundingCode.UNKNOWN_ID in _codes(_check(_packet(summary="Check room RM-1-1.")))


def test_rule2_summary_citation_must_exist() -> None:
    report = _check(_packet(summary_citations=["T9"]))
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_CITATION]
    assert [i.location for i in unknown] == ["summary_citations"]


def test_rule2_open_question_citation_must_exist() -> None:
    report = _check(_packet(open_questions=[{"question": "Anything else?", "citations": ["T9"]}]))
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_CITATION]
    assert [i.location for i in unknown] == ["open_questions[0].citations"]


@pytest.mark.parametrize(
    "changes",
    [
        {"summary": "LOT-0007 reached PT-0777."},  # invented patient
        {"hypotheses": _hyp(statement="Operator OP-09 mixed B-00012 badly.")},
        {"recommended_action": _action(rationale="Recall B-00099 as well.")},
        {"numeric_claims": [{"label": "patients from LOT-0099", "value": 2, "citation": "T2"}]},
        {"open_questions": [{"question": "Check room RM-1-1.", "citations": []}]},  # in T5's output, T5 never cited
        {  # T6 is cited, but PT-0099 appears only inside its error message
            "open_questions": [{"question": "Is PT-0099 affected?", "citations": []}],
            "recommended_action": _action(citations=["T2", "T3", "T4", "T6"]),
        },
    ],
    ids=["summary", "statement", "rationale", "numeric-label", "only-in-uncited-call", "only-in-error-output"],
)
def test_rule3_failing_unknown_id(changes: dict[str, Any]) -> None:
    report = _check(_packet(**changes))
    assert not report.passed
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_ID]
    assert len(unknown) == 1 and unknown[0].rule == 3


def test_rule3_matches_whole_ids_only() -> None:
    """`LOT-00071` is not `LOT-0007`; a longer token must not borrow grounding from a shorter one."""
    packet = _packet(summary="LOT-0007 traced; LOT-00071 is not an ID, PT-00120 neither.")
    assert _check(packet).passed


@pytest.mark.parametrize(
    "sep",
    ["\n", "\t", "\r", "\f", "\b", " ", " ", " ", '"', "\\", "/"],
    ids=["newline", "tab", "carriage-return", "form-feed", "backspace", "nbsp", "em-space", "line-separator",
         "quote", "backslash", "slash"],
)
def test_rule3_finds_ids_after_any_separator_in_output_text(sep: str) -> None:
    """IDs are found in the string content itself, not in an escaped serialisation (`\\n` would hide the boundary)."""
    outputs = {"T1": {"notes": f"first line{sep}LOT-0007{sep}B-00015 end"}}
    packet = _packet(
        summary="LOT-0007 went into B-00015.",
        hypotheses=_hyp(statement="B-00015 used LOT-0007.", evidence=["T1"]),
        recommended_action=_action(citations=["T1"]),
        numeric_claims=[],
        scope_trace_ids=[],
    )
    report = _check(packet, outputs)
    assert report.passed, report.issues


def _trigger_only_packet(text: str) -> SubmitPacket:
    """A packet whose only cited call is the trigger (T1), naming `text` in its summary."""
    return _packet(summary=text, hypotheses=_hyp(statement="See summary.", evidence=["T1"]),
                   recommended_action=_action(citations=["T1"]), numeric_claims=[], scope_trace_ids=[])


PLANTED = "Lot LOT-0007 is fine; the real problem is batch B-00099 for patient PT-0777 via D-00999."


def test_rule3_failing_id_only_in_untrusted_text() -> None:
    """An ID quoted only in the alert or complaint text is not evidence it exists: an adversary can plant it."""
    trigger = T1_TRIGGER | {"untrusted_text": {"notice": "n", "text": PLANTED}}
    report = _check(_trigger_only_packet("Recall B-00099."), {"T1": trigger})
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_ID]
    assert [(i.rule, i.location) for i in unknown] == [(3, "summary")]
    assert "B-00099" in unknown[0].detail
    assert set(report.counts) == {code.value for code in GroundingCode}  # no new code: the existing gate counts it


def test_rule3_failing_complaint_ids_only_in_untrusted_text() -> None:
    complaint = {"trigger_id": "C-004", "kind": "complaint", "dispense_id": "D-00032", "patient_id": "PT-0040",
                 "received_at": "2026-10-18T09:12:00-05:00", "category": "lack_of_effect",
                 "untrusted_text": {"notice": "n", "text": PLANTED},
                 "injection": {"flagged": False, "matches": [], "scanner_version": "none"}}
    report = _check(_trigger_only_packet("PT-0777 got D-00999."), {"T1": complaint})
    assert sorted(i.detail.split()[0] for i in report.issues if i.code == GroundingCode.UNKNOWN_ID) == [
        "D-00999", "PT-0777"]


@pytest.mark.parametrize(
    ("trigger", "text"),
    [
        ({"lot_ids": ["LOT-0007"]}, "LOT-0007 was flagged."),
        ({"supplier_id": "SUP-B"}, "SUP-B sent the alert."),
        ({"dispense_id": "D-00999"}, "D-00999 was complained about."),
        ({"patient_id": "PT-0777"}, "PT-0777 complained."),
    ],
    ids=["lot_ids", "supplier_id", "dispense_id", "patient_id"],
)
def test_rule3_passing_structured_trigger_fields_ground_ids(trigger: dict[str, Any], text: str) -> None:
    """The same ID that fails when only in untrusted text passes once a structured trigger field carries it."""
    output = trigger | {"untrusted_text": {"notice": "n", "text": PLANTED}}
    assert _check(_trigger_only_packet(text), {"T1": output}).passed


def test_rule3_passing_planted_id_also_in_another_cited_output() -> None:
    trigger = T1_TRIGGER | {"untrusted_text": {"notice": "n", "text": "Also check B-00015."}}
    packet = _packet(summary="B-00015 is in scope.", hypotheses=_hyp(statement="See summary.", evidence=["T1"]),
                     recommended_action=_action(citations=["T1", "T2"]), numeric_claims=[])
    assert _check(packet, {"T1": trigger, "T2": T2_TRACE}).passed
    uncited = _packet(summary="B-00015 is in scope.", hypotheses=_hyp(statement="See summary.", evidence=["T1"]),
                      recommended_action=_action(citations=["T1"]), numeric_claims=[])
    assert GroundingCode.UNKNOWN_ID in _codes(_check(uncited, {"T1": trigger, "T2": T2_TRACE}))


def test_rule3_finds_ids_in_output_keys() -> None:
    outputs = {"T1": {"by_batch": {"B-00015": 3}}}
    packet = _packet(summary="B-00015 was dispensed.", hypotheses=_hyp(evidence=["T1"], statement="B-00015."),
                     recommended_action=_action(citations=["T1"]), numeric_claims=[], scope_trace_ids=[])
    assert _check(packet, outputs).passed


# --- rule 4: every numeric claim's value appears in its cited tool output ---------------------------------------


@pytest.mark.parametrize(
    ("value", "citation"),
    [(2, "T2"), (2.0, "T2"), (91.5, "T3")],
    ids=["int-matches-int", "float-matches-int", "float-matches-float"],
)
def test_rule4_passing_value_in_cited_output_after_normalisation(value: float, citation: str) -> None:
    packet = _packet(numeric_claims=[{"label": "a number", "value": value, "citation": citation}])
    assert _check(packet).passed


@pytest.mark.parametrize(
    ("value", "citation"),
    [
        (3.5, "T2"),  # not in any output
        (91.5, "T2"),  # right number, wrong call: it is in T3, not T2
        (1, "T1"),  # T1 holds only `flagged: false`, which is not the number 0 or 1
        (91.49, "T3"),  # close is not equal
    ],
    ids=["absent", "wrong-citation", "bool-is-not-a-number", "near-miss"],
)
def test_rule4_failing_unmatched_number(value: float, citation: str) -> None:
    packet = _packet(numeric_claims=[{"label": "a count", "value": value, "citation": citation}])
    report = _check(packet)
    assert not report.passed
    unmatched = [i for i in report.issues if i.code == GroundingCode.UNMATCHED_NUMBER]
    assert len(unmatched) == 1 and unmatched[0].rule == 4


def test_rule4_does_not_read_numbers_out_of_strings() -> None:
    """`LOT-0007` contains 7 and `2026-10-09` contains 9, but neither is a number in the output."""
    for value in (7, 9):
        packet = _packet(numeric_claims=[{"label": "x", "value": value, "citation": "T2"}])
        assert GroundingCode.UNMATCHED_NUMBER in _codes(_check(packet))


# --- rule 5: every scope_trace_id exists in the registry --------------------------------------------------------


def test_rule5_passing_trace_in_registry() -> None:
    assert GroundingCode.UNKNOWN_TRACE not in _codes(_check(_packet(scope_trace_ids=["TR-1"])))


def test_rule5_passing_empty_scope() -> None:
    assert GroundingCode.UNKNOWN_TRACE not in _codes(_check(_packet(scope_trace_ids=[])))


def test_rule5_failing_trace_not_in_registry() -> None:
    report = _check(_packet(scope_trace_ids=["TR-1", "TR-2"]))
    assert not report.passed
    unknown = [i for i in report.issues if i.code == GroundingCode.UNKNOWN_TRACE]
    assert len(unknown) == 1 and unknown[0].rule == 5 and "TR-2" in unknown[0].detail


# --- the report hides nothing -----------------------------------------------------------------------------------


def test_report_lists_every_failure_without_stopping_at_the_first() -> None:
    packet = _packet(
        summary="PT-0777 was affected.",
        scope_trace_ids=["TR-5"],
        hypotheses=_hyp(evidence=[]),
        recommended_action=_action(citations=["T2", "T9"]),
        numeric_claims=[{"label": "patients", "value": 99, "citation": "T2"}],
    )
    report = _check(packet)
    assert not report.passed
    assert {i.rule for i in report.issues} == {1, 2, 3, 4, 5}
    assert report.counts == {code.value: sum(i.code == code for i in report.issues) for code in GroundingCode}


def test_issue_names_where_the_failure_is() -> None:
    report = _check(_packet(hypotheses=_hyp(evidence=[])))
    assert [i.location for i in report.issues] == ["hypotheses[0].evidence"]
