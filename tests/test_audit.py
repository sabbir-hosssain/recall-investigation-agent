"""S3.1 audit chain (SPEC §11): append-only SQLite, `record_hash = sha256(prev_hash + canonical_json)`, verify.

AC covered here:
- Tamper test: editing any field of any record (every column, every payload key, on every record of a chain)
  breaks `audit.verify` and `recall audit verify`. Edits are made the way an attacker would: drop the append-only
  triggers with raw SQL, then UPDATE/DELETE.
- No update or delete API: the public surface has no mutating name, and raw UPDATE/DELETE/out-of-order INSERT on
  the connection are refused by the table's triggers.
"""

import inspect
import itertools
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from recall import audit, cli
from recall.audit import GENESIS_HASH, AuditKind, AuditRecord

AT = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
COLUMNS = ("seq", "prev_hash", "record_hash", "kind", "packet_hash", "at", "record_json")
MUTATION_NAME = re.compile(
    r"update|delete|remove|drop|truncate|clear|edit|modify|replace|purge|erase|amend|overwrite|set_|vacuum|undo",
    re.IGNORECASE,
)


def _hash(n: int) -> str:
    return f"{n:064x}"


def _fill(conn: sqlite3.Connection, n: int = 4) -> list[AuditRecord]:
    """A chain alternating pending packets and decisions."""
    out = []
    for i in range(n):
        kind = AuditKind.PACKET_PENDING if i % 2 == 0 else AuditKind.DECISION
        payload: dict[str, Any] = {"i": i, "note": f"record {i}", "nested": {"ids": [f"P-{i:05d}"]}}
        out.append(audit.append(conn, kind, _hash(i // 2 + 1), payload, at=AT))
    return out


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "audit.sqlite"


@pytest.fixture
def conn(db: Path) -> sqlite3.Connection:
    c = audit.connect(db)
    yield c
    c.close()


def _drop_triggers(conn: sqlite3.Connection) -> None:
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        conn.execute(f"DROP TRIGGER {name}")
    conn.commit()


def _cli_verify(db: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = cli.main(["audit", "verify", "--audit-db", str(db)])
    return code, capsys.readouterr().out


# --- chain basics --------------------------------------------------------------------------------


def test_append_links_each_record_to_the_previous_one(conn: sqlite3.Connection) -> None:
    records = _fill(conn)
    assert [r.seq for r in records] == list(range(len(records)))
    assert records[0].prev_hash == GENESIS_HASH
    for prev, cur in itertools.pairwise(records):
        assert cur.prev_hash == prev.record_hash
    for r in records:
        assert r.record_hash == audit.chain_hash(r.prev_hash, r)


def test_read_all_returns_what_was_appended(conn: sqlite3.Connection) -> None:
    records = _fill(conn)
    assert audit.read_all(conn) == records


def test_records_persist_across_connections(db: Path) -> None:
    c1 = audit.connect(db)
    records = _fill(c1)
    c1.close()
    c2 = audit.connect(db)
    assert audit.read_all(c2) == records
    assert audit.verify(c2).ok
    c2.close()


def test_intact_chain_verifies(conn: sqlite3.Connection) -> None:
    records = _fill(conn)
    result = audit.verify(conn)
    assert result.ok and result.records == len(records)


def test_empty_log_verifies(conn: sqlite3.Connection) -> None:
    assert audit.verify(conn).ok


def test_cli_verify_ok_on_intact_chain(db: Path, conn: sqlite3.Connection, capsys: pytest.CaptureFixture[str]) -> None:
    _fill(conn)
    code, out = _cli_verify(db, capsys)
    assert code == cli.EXIT_OK
    assert out.startswith("OK")


def test_cli_verify_fails_without_a_log(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["audit", "verify", "--audit-db", str(tmp_path / "missing.sqlite")]) != cli.EXIT_OK


def test_db_path_comes_from_config() -> None:
    assert audit.db_path().name == "recall_audit.sqlite"


# --- AC: tamper test -----------------------------------------------------------------------------


def _tampered_value(column: str, value: Any) -> Any:
    if column == "seq":
        return value + 100
    if column == "at":
        return "2020-01-01T00:00:00+00:00"
    if column == "kind":
        return AuditKind.DECISION.value if value == AuditKind.PACKET_PENDING.value else AuditKind.PACKET_PENDING.value
    if column == "record_json":
        data = json.loads(value)
        data["payload"]["note"] = "edited"
        return json.dumps(data)
    return _hash(999)  # prev_hash, record_hash, packet_hash


@pytest.mark.parametrize("column", COLUMNS)
@pytest.mark.parametrize("target", [0, 1, 2, 3])
def test_editing_any_column_of_any_record_breaks_verify(
    db: Path, conn: sqlite3.Connection, capsys: pytest.CaptureFixture[str], column: str, target: int
) -> None:
    _fill(conn)
    _drop_triggers(conn)
    (value,) = conn.execute(f"SELECT {column} FROM audit_log WHERE seq = ?", (target,)).fetchone()
    conn.execute(f"UPDATE audit_log SET {column} = ? WHERE seq = ?", (_tampered_value(column, value), target))
    conn.commit()
    result = audit.verify(conn)
    assert not result.ok
    if column != "seq":  # a rewritten seq shows up as a gap at whichever row now sits in its place
        assert result.broken_seq == target
    code, out = _cli_verify(db, capsys)
    assert code == cli.EXIT_CHAIN_BROKEN
    assert out.startswith("BROKEN")


def _record_fields() -> list[str]:
    """Every hashed field except seq, the row key (rewriting it is covered by the per-column test)."""
    return [name for name in AuditRecord.model_fields if name not in {"record_hash", "seq"}]


@pytest.mark.parametrize("field", _record_fields())
@pytest.mark.parametrize("target", [0, 3])
def test_editing_any_field_consistently_still_breaks_the_chain(
    conn: sqlite3.Connection, field: str, target: int
) -> None:
    """A careful attacker edits the field in record_json and in its column alike; the hash still catches it."""
    records = _fill(conn)
    _drop_triggers(conn)
    original = records[target]
    changes: dict[str, Any] = {
        "prev_hash": _hash(999),
        "kind": AuditKind.DECISION if original.kind is AuditKind.PACKET_PENDING else AuditKind.PACKET_PENDING,
        "packet_hash": _hash(998),
        "payload": {**original.payload, "note": "edited"},
        "at": datetime(2020, 1, 1, tzinfo=UTC),
    }
    edited = original.model_copy(update={field: changes[field]})
    conn.execute(
        "UPDATE audit_log SET prev_hash = ?, kind = ?, packet_hash = ?, at = ?, record_json = ? WHERE seq = ?",
        (edited.prev_hash, edited.kind.value, edited.packet_hash, edited.at.isoformat(), edited.model_dump_json(),
         target),
    )
    conn.commit()
    result = audit.verify(conn)
    assert not result.ok and result.broken_seq == target


def test_rehashing_an_edited_record_breaks_the_next_link(conn: sqlite3.Connection) -> None:
    """Recomputing the edited record's own hash moves the break to the record after it."""
    records = _fill(conn)
    _drop_triggers(conn)
    edited = records[1].model_copy(update={"payload": {"note": "edited"}})
    edited = edited.model_copy(update={"record_hash": audit.chain_hash(edited.prev_hash, edited)})
    conn.execute("UPDATE audit_log SET record_hash = ?, record_json = ? WHERE seq = 1",
                 (edited.record_hash, edited.model_dump_json()))
    conn.commit()
    result = audit.verify(conn)
    assert not result.ok and result.broken_seq == 2


def test_deleting_a_middle_record_breaks_verify(conn: sqlite3.Connection) -> None:
    _fill(conn)
    _drop_triggers(conn)
    conn.execute("DELETE FROM audit_log WHERE seq = 1")
    conn.commit()
    result = audit.verify(conn)
    assert not result.ok and result.broken_seq == 2


def test_unparseable_record_json_breaks_verify(conn: sqlite3.Connection) -> None:
    _fill(conn)
    _drop_triggers(conn)
    conn.execute("UPDATE audit_log SET record_json = '{\"not\": \"a record\"}' WHERE seq = 0")
    conn.commit()
    result = audit.verify(conn)
    assert not result.ok and result.broken_seq == 0


def test_garbage_file_is_reported_broken(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "audit.sqlite"
    path.write_bytes(b"this is not a sqlite database at all" * 100)
    code, _out = _cli_verify(path, capsys)
    assert code == cli.EXIT_CHAIN_BROKEN


# --- AC: no update or delete API -----------------------------------------------------------------


def _public_names(module: Any) -> set[str]:
    return {name for name, _ in inspect.getmembers(module) if not name.startswith("_")}


def test_audit_api_has_no_mutating_name() -> None:
    names = {n for n in _public_names(audit) if callable(getattr(audit, n)) and getattr(audit, n).__module__ == audit.__name__}
    assert "append" in names
    assert not [n for n in names if MUTATION_NAME.search(n)]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_log SET record_json = '{}' WHERE seq = 0",
        "UPDATE audit_log SET record_hash = 'x'",
        "DELETE FROM audit_log WHERE seq = 0",
        "DELETE FROM audit_log",
        "INSERT INTO audit_log VALUES (7, 'a', 'b', 'DECISION', 'c', 'd', '{}')",
        "INSERT OR REPLACE INTO audit_log VALUES (0, 'a', 'b', 'DECISION', 'c', 'd', '{}')",
    ],
)
def test_raw_sql_cannot_change_written_rows(conn: sqlite3.Connection, sql: str) -> None:
    records = _fill(conn)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(sql)
    conn.rollback()
    assert audit.read_all(conn) == records
    assert audit.verify(conn).ok


def test_triggers_are_recreated_on_connect(db: Path) -> None:
    """A fresh connection reinstalls the guard, so an old file without triggers is protected again."""
    c1 = audit.connect(db)
    _fill(c1)
    _drop_triggers(c1)
    c1.close()
    c2 = audit.connect(db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        c2.execute("DELETE FROM audit_log")
    c2.close()


def test_write_lock_rolls_back_on_error(conn: sqlite3.Connection) -> None:
    _fill(conn, 1)
    with pytest.raises(RuntimeError, match="boom"), audit.write_lock(conn):
        audit.append(conn, AuditKind.DECISION, _hash(1), {"x": 1}, at=AT)
        raise RuntimeError("boom")
    assert len(audit.read_all(conn)) == 1
