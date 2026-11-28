"""Human decision on an investigation packet (SPEC §11): the only code path that writes a Decision to the audit log.

- `log_pending` appends the packet, as assembled by code, as a `PACKET_PENDING` record keyed by its hash.
- `decide` appends a `DECISION` record for a pending packet. `action`, `reason` and `reviewer` are keyword-only
  with no defaults, and a blank reason or reviewer is rejected, so there is no default or automatic decision.
- One decision per packet: a second `decide` on the same packet hash is refused, because it would amount to an
  update. A packet that was never logged as pending cannot be decided.

Nothing here updates or deletes a record; the agent cannot import this module (invariant 2).
"""

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from recall import audit
from recall.audit import HEX64, AuditKind, AuditRecord
from recall.packet import Packet

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class DecisionError(ValueError):
    """The decision is not allowed; nothing was written."""


class DecisionAction(StrEnum):
    RECALL = "RECALL"
    QUARANTINE = "QUARANTINE"
    MONITOR = "MONITOR"
    CLOSE = "CLOSE"
    REQUEST_MORE_INFO = "REQUEST_MORE_INFO"


class Decision(BaseModel):
    """A quality pharmacist's decision. `reason` is required and cannot be blank."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: DecisionAction
    reason: NonBlank
    reviewer: NonBlank
    packet_hash: str = Field(pattern=HEX64)
    at: AwareDatetime


def packet_hash(packet: Packet | dict[str, Any]) -> str:
    """sha256 of the packet as sorted, compact JSON (Pydantic JSON mode)."""
    data = packet.model_dump(mode="json") if isinstance(packet, Packet) else packet
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _records_for(conn: sqlite3.Connection, digest: str) -> list[AuditRecord]:
    return [r for r in audit.read_all(conn) if r.packet_hash == digest]


def log_pending(conn: sqlite3.Connection, packet: Packet, *, at: datetime | None = None) -> AuditRecord:
    """Append the packet as pending review, or return its existing pending record if it is already logged."""
    data = packet.model_dump(mode="json")
    digest = packet_hash(data)
    with audit.write_lock(conn):
        for record in _records_for(conn, digest):
            if record.kind is AuditKind.PACKET_PENDING:
                return record
        return audit.append(conn, AuditKind.PACKET_PENDING, digest, data, at=at)


def decide(
    conn: sqlite3.Connection,
    *,
    packet_hash: str,
    action: DecisionAction | str,
    reason: str,
    reviewer: str,
    at: datetime | None = None,
) -> AuditRecord:
    """Validate a human decision and append it. Raises `DecisionError` (or `ValidationError`) and writes nothing
    if the packet is not pending or is already decided."""
    decision = Decision(action=action, reason=reason, reviewer=reviewer, packet_hash=packet_hash,
                        at=at if at is not None else datetime.now(UTC))
    with audit.write_lock(conn):
        records = _records_for(conn, decision.packet_hash)
        kinds = {r.kind for r in records}
        if AuditKind.PACKET_PENDING not in kinds:
            raise DecisionError(f"packet {packet_hash[:12]}... is not logged as pending; log it first")
        if AuditKind.DECISION in kinds:
            decided = next(r.seq for r in records if r.kind is AuditKind.DECISION)
            raise DecisionError(f"packet {packet_hash[:12]}... was already decided at seq {decided}")
        return audit.append(conn, AuditKind.DECISION, decision.packet_hash, decision.model_dump(mode="json"),
                            at=decision.at)
