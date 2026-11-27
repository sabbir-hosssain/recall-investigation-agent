"""Round-trip and rejection tests for the frozen data contract (src/recall/schema.py, SPEC §4 and §7)."""

import json

import pytest
from pydantic import BaseModel, ValidationError

from recall import schema as s

SAMPLES: dict[type[BaseModel], dict] = {
    s.Site: {"site_id": "SITE-1", "name": "SH North", "state": "NY"},
    s.Room: {"room_id": "RM-1-1", "site_id": "SITE-1", "kind": "nonsterile_compounding"},
    s.Supplier: {"supplier_id": "SUP-B", "name": "Supplier Beta"},
    s.IngredientLot: {
        "lot_id": "LOT-0007", "ingredient": "lidocaine", "supplier_id": "SUP-B",
        "received_on": "2026-10-06", "expires_on": "2027-10-06",
        "coa": {"assay_pct": 91.5, "identity_pass": True, "notes": "low assay"}, "status": "released",
    },
    s.Batch: {
        "batch_id": "B-00012", "site_id": "SITE-1", "room_id": "RM-1-1", "formula_id": "SHF-002",
        "formula_version": "1.0", "compounded_at": "2026-10-09T10:15:00-05:00", "operator_id": "OP-03",
        "verifier_id": "OP-07", "equipment_ids": ["EQ-101"], "ingredient_lot_ids": ["LOT-0003", "LOT-0007"],
        "quantity_made": 120.0, "record_status": "complete", "deviations": [],
    },
    s.EnvReading: {
        "reading_id": "ENV-00044", "room_id": "RM-1-1", "taken_at": "2026-10-09T08:00:00-05:00",
        "kind": "viable_air", "value": 14.0, "action_level_exceeded": True,
    },
    s.Patient: {"patient_id": "PT-0012", "name": "Avery Testpatient", "home_site_id": "SITE-1",
                "channel": "TeleHealthSH", "state": "NJ"},
    s.Dispense: {
        "dispense_id": "D-00031", "rx_id": "RX-00031", "patient_id": "PT-0012", "batch_id": "B-00012",
        "quantity": 30.0, "dispensed_at": "2026-10-10T14:02:00-05:00", "prescriber": "Dr. Fictional Example",
        "channel": "walk_in",
    },
    s.Complaint: {
        "complaint_id": "C-004", "dispense_id": "D-00031", "patient_id": "PT-0012",
        "received_at": "2026-10-18T09:12:00-05:00", "category": "lack_of_effect", "text": "Cream didn't help.",
    },
    s.SupplierAlert: {
        "alert_id": "A-001", "supplier_id": "SUP-B", "ingredient": "lidocaine", "lot_ids": [],
        "received_on": "2026-11-02", "text": "Lots received in October may be affected.",
    },
}


@pytest.mark.parametrize("model", list(SAMPLES), ids=lambda m: m.__name__)
def test_round_trip_through_json(model: type[BaseModel]) -> None:
    obj = model.model_validate(SAMPLES[model])
    line = obj.model_dump_json()
    assert json.loads(line)["synthetic"] is True
    assert model.model_validate_json(line) == obj


@pytest.mark.parametrize("model", list(SAMPLES), ids=lambda m: m.__name__)
def test_rejects_unknown_keys_and_non_synthetic(model: type[BaseModel]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**SAMPLES[model], "unexpected": 1})
    with pytest.raises(ValidationError):
        model.model_validate({**SAMPLES[model], "synthetic": False})


@pytest.mark.parametrize("model", list(SAMPLES), ids=lambda m: m.__name__)
def test_records_are_immutable(model: type[BaseModel]) -> None:
    obj = model.model_validate(SAMPLES[model])
    with pytest.raises(ValidationError):
        obj.synthetic = True  # type: ignore[misc]


def test_universe_files_cover_every_entity() -> None:
    assert set(s.UNIVERSE_FILES.values()) == set(SAMPLES)
    assert all(name.endswith(".jsonl") for name in s.UNIVERSE_FILES)
    assert "patients.jsonl" in s.UNIVERSE_FILES  # the only file with names (ADR-0004)


@pytest.mark.parametrize(
    ("model", "field", "bad"),
    [
        (s.Site, "site_id", "SITE-4"),
        (s.Site, "name", "Some Other Pharmacy"),
        (s.Supplier, "name", "Supplier Epsilon"),
        (s.IngredientLot, "lot_id", "LOT-7"),
        (s.Batch, "batch_id", "B-12"),
        (s.Batch, "formula_id", "SHF-1"),
        (s.Batch, "ingredient_lot_ids", []),
        (s.Batch, "compounded_at", "2026-10-09T10:15:00"),  # naive timestamps are ambiguous
        (s.Patient, "patient_id", "PT-12"),
        (s.Patient, "channel", "mail"),
        (s.Dispense, "dispense_id", "D-31"),
        (s.Complaint, "complaint_id", "C-4"),
        (s.SupplierAlert, "alert_id", "A-1"),
    ],
)
def test_rejects_bad_values(model: type[BaseModel], field: str, bad: object) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**SAMPLES[model], field: bad})


def test_room_and_batch_must_match_their_site() -> None:
    with pytest.raises(ValidationError):
        s.Room.model_validate({**SAMPLES[s.Room], "site_id": "SITE-2"})
    with pytest.raises(ValidationError):
        s.Batch.model_validate({**SAMPLES[s.Batch], "site_id": "SITE-2"})


def test_lot_expiry_after_receipt_and_unique_batch_lots() -> None:
    with pytest.raises(ValidationError):
        s.IngredientLot.model_validate({**SAMPLES[s.IngredientLot], "expires_on": "2026-10-01"})
    with pytest.raises(ValidationError):
        s.Batch.model_validate({**SAMPLES[s.Batch], "ingredient_lot_ids": ["LOT-0007", "LOT-0007"]})


def test_complaint_dispense_is_optional_and_alert_lots_may_be_empty() -> None:
    assert s.Complaint.model_validate({**SAMPLES[s.Complaint], "dispense_id": None}).dispense_id is None
    assert s.SupplierAlert.model_validate(SAMPLES[s.SupplierAlert]).lot_ids == []


PACKET = {
    "summary": "LOT-0007 reached 2 patients.",
    "scope_trace_ids": ["TR-1"],
    "hypotheses": [{"statement": "Low assay.", "likelihood": "high", "root_cause": "ingredient_potency", "evidence": ["T3"], "counter_evidence": []}],
    "recommended_action": {"action": "RECALL_CANDIDATE", "rationale": "Sub-potent lot.", "citations": ["T2"]},
    "numeric_claims": [{"label": "patients", "value": 2, "citation": "T2"}],
    "open_questions": [],
}


def test_submit_packet_round_trip() -> None:
    p = s.SubmitPacket.model_validate(PACKET)
    assert s.SubmitPacket.model_validate_json(p.model_dump_json()) == p


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p | {"summary": " ".join(["word"] * (s.SUMMARY_MAX_WORDS + 1))},
        lambda p: p | {"scope_trace_ids": ["T1"]},
        lambda p: p | {"recommended_action": {**p["recommended_action"], "action": "RECALL"}},
        lambda p: p | {"recommended_action": {**p["recommended_action"], "citations": ["TR-1"]}},
        lambda p: p | {"affected": {"patient_ids": ["PT-0012"]}},  # scope is attached by code, never by the model
        lambda p: p | {"status": "SUBMITTED"},
        lambda p: p | {"open_questions": ["a bare string is no longer accepted"]},
        lambda p: p | {"open_questions": [{"question": "Q?", "citations": ["TR-1"]}]},
        lambda p: p | {"summary_citations": ["TR-1"]},
        lambda p: p | {"hypotheses": [{k: v for k, v in p["hypotheses"][0].items() if k != "root_cause"}]},
        lambda p: p | {"hypotheses": [{**p["hypotheses"][0], "root_cause": "bad_luck"}]},
    ],
)
def test_submit_packet_rejects(mutate) -> None:
    with pytest.raises(ValidationError):
        s.SubmitPacket.model_validate(mutate(dict(PACKET)))


def test_summary_at_the_word_limit_is_accepted() -> None:
    s.SubmitPacket.model_validate(PACKET | {"summary": " ".join(["word"] * s.SUMMARY_MAX_WORDS)})


def test_grounded_id_pattern_finds_every_spec_prefix_and_nothing_else() -> None:
    text = "LOT-0007 B-00012 D-00031 PT-0012 C-004 A-001 RM-1-1 OP-03 TR-1 T4 SHF-002 EQ-101 ENV-00044"
    found = s.GROUNDED_ID_PATTERN.findall(text)
    assert found == ["LOT-0007", "B-00012", "D-00031", "PT-0012", "C-004", "A-001", "RM-1-1", "OP-03"]
