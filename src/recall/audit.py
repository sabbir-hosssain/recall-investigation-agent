"""Append-only, hash-chained SQLite audit log (SPEC §11).

Ported from compound-intake-demo@17abb19 `src/intake/audit.py`. The record is generic here: a `kind`
(`PACKET_PENDING` or `DECISION`), the `packet_hash` it is about, and a JSON `payload`; `recall.decision`
decides what goes in it.

The API can append, read and verify records; it has no update or delete function. The table also carries
triggers that abort any UPDATE or DELETE and any INSERT that is not the next `seq`, so even raw SQL on the
connection cannot change or remove a written row.

Chain: `record_hash = sha256(prev_hash + canonical_json(record))`, where canonical JSON is the record without
its own `record_hash`, dumped in Pydantic JSON mode with sorted keys and compact separators. The first record
links to `GENESIS_HASH`. `append` computes `seq`, `prev_hash` and `record_hash` from the chain head under
SQLite's write lock; `verify` recomputes the whole chain and reports the first broken link.
"""

import hashlib
import json
import sqlite3
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

GENESIS_HASH = "0" * 64
HEX64 = r"^[0-9a-f]{64}$"

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config.toml"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    seq         INTEGER PRIMARY KEY,
    prev_hash   TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    kind        TEXT NOT NULL,
    packet_hash TEXT NOT NULL,
    at          TEXT NOT NULL,
    record_json TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not allowed');
END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not allowed');
END;
CREATE TRIGGER IF NOT EXISTS audit_log_next_seq_only
BEFORE INSERT ON audit_log
WHEN NEW.seq IS NOT (SELECT COALESCE(MAX(seq) + 1, 0) FROM audit_log)
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only: seq must be the next number');
END;
"""

_INSERT = (
    "INSERT INTO audit_log (seq, prev_hash, record_hash, kind, packet_hash, at, record_json) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)
_SELECT_ROWS = "SELECT seq, prev_hash, record_hash, kind, packet_hash, at, record_json FROM audit_log ORDER BY seq"


class AuditKind(StrEnum):
    PACKET_PENDING = "PACKET_PENDING"
    DECISION = "DECISION"


class AuditRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seq: int = Field(ge=0)
    prev_hash: str = Field(pattern=HEX64)
    record_hash: str = Field(pattern=HEX64)
    kind: AuditKind
    packet_hash: str = Field(pattern=HEX64)
    payload: dict[str, Any]
    at: AwareDatetime


def db_path(config_path: Path = CONFIG_PATH) -> Path:
    """Audit DB path from `[paths].audit_db` in config.toml; relative paths resolve from the repo root."""
    config = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    path = Path(config["paths"]["audit_db"])
    return path if path.is_absolute() else REPO_ROOT / path


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open (creating if needed) the audit DB. Defaults to the path in config.toml."""
    target = Path(path) if path is not None else db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.executescript(_SCHEMA)
    return conn


@contextmanager
def write_lock(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Hold SQLite's write lock (`BEGIN IMMEDIATE`) for the block; commit on exit, roll back on error."""
    if conn.in_transaction:
        raise RuntimeError("write_lock needs a connection with no open transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def next_seq(conn: sqlite3.Connection) -> int:
    """The `seq` the next appended record carries (0 for an empty log)."""
    (value,) = conn.execute("SELECT COALESCE(MAX(seq) + 1, 0) FROM audit_log").fetchone()
    return int(value)


def _head_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT record_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    return row[0] if row else GENESIS_HASH


def _insert(conn: sqlite3.Connection, kind: AuditKind, packet_hash: str, payload: dict[str, Any],
            at: datetime) -> AuditRecord:
    prev_hash = _head_hash(conn)
    unsigned = AuditRecord(seq=next_seq(conn), prev_hash=prev_hash, record_hash=GENESIS_HASH, kind=kind,
                           packet_hash=packet_hash, payload=payload, at=at)
    record = unsigned.model_copy(update={"record_hash": chain_hash(prev_hash, unsigned)})
    conn.execute(_INSERT, (record.seq, record.prev_hash, record.record_hash, record.kind.value,
                           record.packet_hash, record.at.isoformat(), record.model_dump_json()))
    return record


def append(conn: sqlite3.Connection, kind: AuditKind, packet_hash: str, payload: dict[str, Any], *,
           at: datetime | None = None) -> AuditRecord:
    """Append one record linked to the chain head and return it.

    Inside `write_lock` the insert commits when the lock ends (so a caller can read the log and append as one
    unit); otherwise this takes the lock itself.
    """
    when = at if at is not None else datetime.now(UTC)
    if conn.in_transaction:
        return _insert(conn, AuditKind(kind), packet_hash, payload, when)
    with write_lock(conn):
        return _insert(conn, AuditKind(kind), packet_hash, payload, when)


def read_all(conn: sqlite3.Connection) -> list[AuditRecord]:
    """Every record in `seq` order."""
    rows = conn.execute("SELECT record_json FROM audit_log ORDER BY seq").fetchall()
    return [AuditRecord.model_validate_json(json_text) for (json_text,) in rows]


# --- hash chain ---------------------------------------------------------------------------------


def canonical_json(record: AuditRecord) -> str:
    """The record minus its own hash, as sorted, compact JSON."""
    payload = record.model_dump(mode="json", exclude={"record_hash"})
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def chain_hash(prev_hash: str, record: AuditRecord) -> str:
    """`sha256(prev_hash + canonical_json(record))` as lowercase hex."""
    return hashlib.sha256((prev_hash + canonical_json(record)).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class VerifyResult:
    """Outcome of `verify`: how many records were checked and the first broken link, if any."""

    records: int
    broken_seq: int | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.broken_seq is None


def _row_problem(row: tuple, expected_seq: int, prev_hash: str) -> str | None:
    """Why this row breaks the chain, or None if it links correctly."""
    seq, col_prev, col_hash, col_kind, col_packet, col_at, record_json = row
    if seq != expected_seq:
        return f"seq gap: expected seq {expected_seq}, found {seq}"
    try:
        record = AuditRecord.model_validate_json(record_json)
    except ValidationError as error:
        return f"record_json does not parse as an AuditRecord ({error.error_count()} errors)"
    columns = {
        "seq": (seq, record.seq),
        "prev_hash": (col_prev, record.prev_hash),
        "record_hash": (col_hash, record.record_hash),
        "kind": (col_kind, record.kind.value),
        "packet_hash": (col_packet, record.packet_hash),
        "at": (col_at, record.at.isoformat()),
    }
    for name, (column, stored) in columns.items():
        if column != stored:
            return f"column {name} disagrees with record_json"
    if record.prev_hash != prev_hash:
        return f"prev_hash {record.prev_hash[:12]}... does not match the previous record_hash {prev_hash[:12]}..."
    recomputed = chain_hash(record.prev_hash, record)
    if record.record_hash != recomputed:
        return f"record_hash {record.record_hash[:12]}... does not match the recomputed {recomputed[:12]}..."
    return None


def verify(conn: sqlite3.Connection) -> VerifyResult:
    """Recompute the chain in `seq` order and stop at the first broken link. Read-only."""
    prev_hash = GENESIS_HASH
    checked = 0
    for row in conn.execute(_SELECT_ROWS):
        problem = _row_problem(row, checked, prev_hash)
        if problem is not None:
            return VerifyResult(records=checked, broken_seq=row[0], reason=problem)
        prev_hash = row[2]
        checked += 1
    return VerifyResult(records=checked)
