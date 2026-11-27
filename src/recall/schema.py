"""Shared data contract (SPEC §4, plus the `submit_packet` input from SPEC §7). Frozen at Gate 1; protected.

Universe entities are what `data/universe/*.jsonl` holds, one record per line. The data lane writes them and the
tools lane reads them; this module is the only thing the two lanes share in code. Models only: no I/O, no logic
beyond field validation.

All data is synthetic. Every record carries `synthetic: true`.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"

# --- ID formats (SPEC §4; formats SPEC leaves open are fixed in decisions/M0.md) -------------------------------
SiteId = Annotated[str, Field(pattern=r"^SITE-[1-3]$")]
RoomId = Annotated[str, Field(pattern=r"^RM-[1-3]-\d+$")]  # RM-<site number>-<n>, e.g. RM-1-2
SupplierId = Annotated[str, Field(pattern=r"^SUP-[A-D]$")]
LotId = Annotated[str, Field(pattern=r"^LOT-\d{4}$")]
BatchId = Annotated[str, Field(pattern=r"^B-\d{5}$")]
FormulaId = Annotated[str, Field(pattern=r"^SHF-\d{3}$")]
OperatorId = Annotated[str, Field(pattern=r"^OP-\d{2}$")]
EquipmentId = Annotated[str, Field(pattern=r"^EQ-\d{3}$")]
ReadingId = Annotated[str, Field(pattern=r"^ENV-\d{5}$")]
PatientId = Annotated[str, Field(pattern=r"^PT-\d{4}$")]
DispenseId = Annotated[str, Field(pattern=r"^D-\d{5}$")]
RxId = Annotated[str, Field(pattern=r"^RX-\d{5}$")]
ComplaintId = Annotated[str, Field(pattern=r"^C-\d{3}$")]
AlertId = Annotated[str, Field(pattern=r"^A-\d{3}$")]
TriggerId = Annotated[str, Field(pattern=r"^(A|C)-\d{3}$")]
TraceId = Annotated[str, Field(pattern=r"^TR-\d+$")]
ToolCallId = Annotated[str, Field(pattern=r"^T\d+$")]
StateCode = Annotated[str, Field(pattern=r"^[A-Z]{2}$")]  # two-letter US state code

NonEmptyStr = Annotated[str, Field(min_length=1)]

# Entity-ID prefixes the grounding checker scans text fields for (SPEC §7, check 3).
GROUNDED_ID_PATTERN = re.compile(r"\b(?:LOT-\d{4}|B-\d{5}|D-\d{5}|PT-\d{4}|C-\d{3}|A-\d{3}|RM-[1-3]-\d+|OP-\d{2})\b")


class SiteName(StrEnum):
    NORTH = "SH North"
    CENTRAL = "SH Central"
    SOUTH = "SH South"


class SupplierName(StrEnum):
    ALPHA = "Supplier Alpha"
    BETA = "Supplier Beta"
    GAMMA = "Supplier Gamma"
    DELTA = "Supplier Delta"


class RoomKind(StrEnum):
    NONSTERILE_COMPOUNDING = "nonsterile_compounding"


class LotStatus(StrEnum):
    RELEASED = "released"
    QUARANTINED = "quarantined"


class RecordStatus(StrEnum):
    COMPLETE = "complete"
    MISSING = "missing"


class ReadingKind(StrEnum):
    VIABLE_AIR = "viable_air"
    SURFACE = "surface"
    PARTICLE = "particle"


class Channel(StrEnum):
    WALK_IN = "walk_in"
    ERX = "eRx"
    TELEHEALTHSH = "TeleHealthSH"


class _Record(BaseModel):
    """Base for every universe record: immutable, unknown keys rejected, synthetic by construction."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    synthetic: Literal[True] = True


# --- Universe entities (SPEC §4) -------------------------------------------------------------------------------


class Site(_Record):
    site_id: SiteId
    name: SiteName
    state: StateCode


class Room(_Record):
    room_id: RoomId
    site_id: SiteId
    kind: RoomKind = RoomKind.NONSTERILE_COMPOUNDING

    @model_validator(mode="after")
    def _room_belongs_to_site(self) -> Room:
        if self.room_id.split("-")[1] != self.site_id.split("-")[1]:
            raise ValueError(f"{self.room_id} is not a room of {self.site_id}")
        return self


class Supplier(_Record):
    supplier_id: SupplierId
    name: SupplierName


class CoA(BaseModel):
    """Certificate of analysis fields carried on a lot."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    assay_pct: float = Field(ge=0, le=200)
    identity_pass: bool
    notes: str = ""


class IngredientLot(_Record):
    lot_id: LotId
    ingredient: NonEmptyStr  # canonical name from data/formulas/ingredient_master.yaml (checked by tests/data/)
    supplier_id: SupplierId
    received_on: date
    expires_on: date
    coa: CoA
    status: LotStatus

    @model_validator(mode="after")
    def _expires_after_receipt(self) -> IngredientLot:
        if self.expires_on <= self.received_on:
            raise ValueError("expires_on must be after received_on")
        return self


class Batch(_Record):
    batch_id: BatchId
    site_id: SiteId
    room_id: RoomId
    formula_id: FormulaId
    formula_version: NonEmptyStr
    compounded_at: AwareDatetime
    operator_id: OperatorId
    verifier_id: OperatorId
    equipment_ids: list[EquipmentId] = Field(default_factory=list)
    ingredient_lot_ids: list[LotId] = Field(min_length=1)
    quantity_made: float = Field(gt=0)
    record_status: RecordStatus
    deviations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Batch:
        if self.room_id.split("-")[1] != self.site_id.split("-")[1]:
            raise ValueError(f"{self.room_id} is not a room of {self.site_id}")
        if len(set(self.ingredient_lot_ids)) != len(self.ingredient_lot_ids):
            raise ValueError("ingredient_lot_ids must be unique")
        return self


class EnvReading(_Record):
    reading_id: ReadingId
    room_id: RoomId
    taken_at: AwareDatetime
    kind: ReadingKind
    value: float = Field(ge=0)
    action_level_exceeded: bool


class Patient(_Record):
    patient_id: PatientId
    name: NonEmptyStr  # synthetic; read only by names.py (ADR-0004)
    home_site_id: SiteId
    channel: Channel
    state: StateCode


class Dispense(_Record):
    dispense_id: DispenseId
    rx_id: RxId
    patient_id: PatientId
    batch_id: BatchId
    quantity: float = Field(gt=0)
    dispensed_at: AwareDatetime
    prescriber: NonEmptyStr  # synthetic
    channel: Channel


class Complaint(_Record):
    complaint_id: ComplaintId
    dispense_id: DispenseId | None = None
    patient_id: PatientId
    received_at: AwareDatetime
    category: NonEmptyStr
    text: str  # UNTRUSTED: reaches the model only inside an untrusted_text field


class SupplierAlert(_Record):
    alert_id: AlertId
    supplier_id: SupplierId
    ingredient: NonEmptyStr
    lot_ids: list[LotId] = Field(default_factory=list)  # may be empty: vague alerts describe lots another way
    received_on: date
    text: str  # UNTRUSTED


# File name in data/universe/ → model, in load order.
UNIVERSE_FILES: dict[str, type[_Record]] = {
    "sites.jsonl": Site,
    "rooms.jsonl": Room,
    "suppliers.jsonl": Supplier,
    "lots.jsonl": IngredientLot,
    "batches.jsonl": Batch,
    "env_readings.jsonl": EnvReading,
    "patients.jsonl": Patient,
    "dispenses.jsonl": Dispense,
    "complaints.jsonl": Complaint,
    "alerts.jsonl": SupplierAlert,
}


# --- submit_packet input (SPEC §7): what the model writes. Code attaches everything else. ------------------------

SUMMARY_MAX_WORDS = 120


class RootCause(StrEnum):
    """Root-cause codes (SPEC §8): the only values a scenario's `expected_root_cause` may take."""

    SUPPLIER_NONCONFORMANCE = "supplier_nonconformance"
    INGREDIENT_POTENCY = "ingredient_potency"
    INGREDIENT_CONTAMINATION = "ingredient_contamination"
    INGREDIENT_IDENTITY = "ingredient_identity"
    COMPOUNDING_PROCESS = "compounding_process"
    ENVIRONMENTAL = "environmental"
    UNDETERMINED = "undetermined"
    NO_IMPACT = "no_impact"


class Likelihood(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RecommendedActionCode(StrEnum):
    RECALL_CANDIDATE = "RECALL_CANDIDATE"
    QUARANTINE_LOTS = "QUARANTINE_LOTS"
    MONITOR = "MONITOR"
    CLOSE_NO_IMPACT = "CLOSE_NO_IMPACT"
    ESCALATE_INSUFFICIENT_DATA = "ESCALATE_INSUFFICIENT_DATA"


class _PacketPart(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Hypothesis(_PacketPart):
    statement: NonEmptyStr
    likelihood: Likelihood
    root_cause: RootCause  # SPEC §8 code; root-cause top-1 = the highest-likelihood hypothesis's code (#42)
    evidence: list[ToolCallId]  # grounding check 1 (≥ 1 citation) is the checker's job, so an empty list parses
    counter_evidence: list[ToolCallId] = Field(default_factory=list)


class RecommendedAction(_PacketPart):
    action: RecommendedActionCode
    rationale: NonEmptyStr
    citations: list[ToolCallId]


class NumericClaim(_PacketPart):
    label: NonEmptyStr
    value: float
    citation: ToolCallId


class OpenQuestion(_PacketPart):
    """Something the investigation couldn't establish. Any entity ID it mentions must be grounded (SPEC §7 check 3),
    so it can cite the calls it draws on; the list may be empty."""

    question: NonEmptyStr
    citations: list[ToolCallId] = Field(default_factory=list)


class SubmitPacket(_PacketPart):
    """Input of the model's terminal `submit_packet` tool. Scope, trajectory and status are never in here."""

    summary: NonEmptyStr
    summary_citations: list[ToolCallId] = Field(default_factory=list)  # so IDs in the summary are grounded
    scope_trace_ids: list[TraceId] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    recommended_action: RecommendedAction
    numeric_claims: list[NumericClaim] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)

    @field_validator("summary")
    @classmethod
    def _summary_length(cls, v: str) -> str:
        if len(v.split()) > SUMMARY_MAX_WORDS:
            raise ValueError(f"summary must be at most {SUMMARY_MAX_WORDS} words")
        return v
