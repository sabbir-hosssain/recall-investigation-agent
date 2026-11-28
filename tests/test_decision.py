"""S3.1 decision (SPEC §11): reason required on every Decision, no update or delete API, `recall decide`.

Packets are assembled by the real `assemble_packet` from the mini fixture (tests/fixtures/mini/), so the packet
shape is whatever the code builds, not a hand-written dict.
"""

import inspect
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from recall import audit, cli, decision
from recall.audit import AuditKind
from recall.decision import Decision, DecisionAction, DecisionError, decide, log_pending, packet_hash
from recall.packet import Packet, RunMetadata, ToolCall, assemble_packet
from recall.store import Store
from recall.tools import TraceRegistry, trace_forward

MINI = Path(__file__).parent / "fixtures" / "mini"
AT = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
REVIEWER = "QP reviewer 1"
META = RunMetadata(
    model_id="model-under-test",
    prompt_sha256="p" * 64,
    tools_schema_sha256="s" * 64,
    universe_version="mini",
    step_count=1,
    input_tokens=10,
    output_tokens=10,
)
MUTATION_NAME = re.compile(
    r"update|delete|remove|drop|truncate|clear|edit|modify|replace|purge|erase|amend|overwrite|set_|vacuum|undo"
    r"|revoke|retract|cancel",
    re.IGNORECASE,
)


def _packet(lot_id: str = "LOT-0001") -> Packet:
    """A budget-escalated packet whose registry holds one real trace (scope attached by code)."""
    store = Store.from_dir(MINI)
    registry = TraceRegistry()
    out = trace_forward(store, registry, [lot_id])
    call = ToolCall(call_id="T1", tool="trace_forward", input={"lot_ids": [lot_id]}, output=out)
    return assemble_packet(None, [call], registry, metadata=META)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "audit.sqlite"


@pytest.fixture
def conn(db: Path) -> sqlite3.Connection:
    c = audit.connect(db)
    yield c
    c.close()


def _decide(conn: sqlite3.Connection, digest: str, **changes: Any) -> audit.AuditRecord:
    kwargs: dict[str, Any] = {"action": DecisionAction.RECALL, "reason": "Patients received the lot.",
                              "reviewer": REVIEWER, "at": AT}
    return decide(conn, packet_hash=digest, **{**kwargs, **changes})


# --- the happy path ------------------------------------------------------------------------------


def test_pending_then_decision_are_chained(conn: sqlite3.Connection) -> None:
    packet = _packet()
    pending = log_pending(conn, packet, at=AT)
    record = _decide(conn, pending.packet_hash)
    assert [r.kind for r in audit.read_all(conn)] == [AuditKind.PACKET_PENDING, AuditKind.DECISION]
    assert pending.packet_hash == record.packet_hash == packet_hash(packet)
    assert Packet.model_validate(pending.payload) == packet
    assert Decision.model_validate(record.payload).action is DecisionAction.RECALL
    assert audit.verify(conn).ok


def test_packet_hash_is_stable_and_content_sensitive() -> None:
    a, b = _packet("LOT-0001"), _packet("LOT-0002")
    assert packet_hash(a) == packet_hash(_packet("LOT-0001"))
    assert packet_hash(a) != packet_hash(b)


def test_logging_the_same_packet_twice_returns_the_first_record(conn: sqlite3.Connection) -> None:
    packet = _packet()
    first = log_pending(conn, packet, at=AT)
    again = log_pending(conn, packet, at=AT)
    assert again == first
    assert len(audit.read_all(conn)) == 1


@pytest.mark.parametrize("action", list(DecisionAction))
def test_every_action_can_be_recorded(conn: sqlite3.Connection, action: DecisionAction) -> None:
    pending = log_pending(conn, _packet(), at=AT)
    record = _decide(conn, pending.packet_hash, action=action)
    assert record.payload["action"] == action.value


def test_spec_actions() -> None:
    assert {a.value for a in DecisionAction} == {"RECALL", "QUARANTINE", "MONITOR", "CLOSE", "REQUEST_MORE_INFO"}


# --- AC: reason required on every Decision ---------------------------------------------------------


def _decision_data(**changes: Any) -> dict[str, Any]:
    data = {"action": "CLOSE", "reason": "No dispenses.", "reviewer": REVIEWER, "packet_hash": "a" * 64, "at": AT}
    return {**data, **changes}


def test_decision_model_requires_a_reason() -> None:
    data = _decision_data()
    del data["reason"]
    with pytest.raises(ValidationError, match="reason"):
        Decision.model_validate(data)


@pytest.mark.parametrize("reason", ["", " ", "\n\t ", None])
def test_decision_model_rejects_blank_reason(reason: Any) -> None:
    with pytest.raises(ValidationError, match="reason"):
        Decision.model_validate(_decision_data(reason=reason))


@pytest.mark.parametrize("reviewer", ["", "  "])
def test_decision_model_rejects_blank_reviewer(reviewer: str) -> None:
    with pytest.raises(ValidationError, match="reviewer"):
        Decision.model_validate(_decision_data(reviewer=reviewer))


@pytest.mark.parametrize("field", ["action", "reason", "reviewer"])
def test_decide_has_no_default_for_human_fields(field: str) -> None:
    param = inspect.signature(decide).parameters[field]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is inspect.Parameter.empty


@pytest.mark.parametrize("reason", ["", "   "])
def test_decide_with_blank_reason_writes_nothing(conn: sqlite3.Connection, reason: str) -> None:
    pending = log_pending(conn, _packet(), at=AT)
    with pytest.raises(ValidationError):
        _decide(conn, pending.packet_hash, reason=reason)
    assert audit.read_all(conn) == [pending]


def test_every_decision_record_in_the_log_has_a_reason(conn: sqlite3.Connection) -> None:
    for lot in ("LOT-0001", "LOT-0002", "LOT-0003"):
        pending = log_pending(conn, _packet(lot), at=AT)
        _decide(conn, pending.packet_hash, reason=f"Reviewed {lot}.")
    decisions = [r for r in audit.read_all(conn) if r.kind is AuditKind.DECISION]
    assert len(decisions) == 3
    assert all(Decision.model_validate(r.payload).reason.strip() for r in decisions)


def test_decision_rejects_unknown_action_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        Decision.model_validate(_decision_data(action="APPROVE"))
    with pytest.raises(ValidationError):
        Decision.model_validate(_decision_data(auto=True))


# --- only a pending packet, only once --------------------------------------------------------------


def test_cannot_decide_a_packet_that_is_not_pending(conn: sqlite3.Connection) -> None:
    with pytest.raises(DecisionError, match="pending"):
        _decide(conn, packet_hash(_packet()))
    assert audit.read_all(conn) == []


def test_second_decision_on_the_same_packet_is_refused(conn: sqlite3.Connection) -> None:
    pending = log_pending(conn, _packet(), at=AT)
    first = _decide(conn, pending.packet_hash)
    with pytest.raises(DecisionError, match="already decided"):
        _decide(conn, pending.packet_hash, action=DecisionAction.CLOSE, reason="Changed my mind.")
    assert audit.read_all(conn) == [pending, first]


# --- AC: no update or delete API -------------------------------------------------------------------


def test_decision_api_has_no_mutating_name() -> None:
    names = {name for name, obj in inspect.getmembers(decision)
             if not name.startswith("_") and callable(obj) and getattr(obj, "__module__", "") == decision.__name__}
    assert {"decide", "log_pending"} <= names
    assert not [n for n in names if MUTATION_NAME.search(n)]


def test_decision_is_frozen() -> None:
    d = Decision.model_validate(_decision_data())
    with pytest.raises(ValidationError):
        d.reason = "edited"  # type: ignore[misc]


@pytest.mark.parametrize("module", [audit, decision, cli])
def test_no_update_or_delete_sql_in_source(module: Any) -> None:
    """The only UPDATE/DELETE text in the audit code is inside the triggers that forbid them."""
    source = inspect.getsource(module)
    statements = re.findall(r"\b(UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", source, re.IGNORECASE)
    assert statements == []


# --- recall decide ---------------------------------------------------------------------------------


def _packet_file(tmp_path: Path, packet: Packet) -> Path:
    path = tmp_path / "packet.json"
    path.write_text(packet.model_dump_json(), encoding="utf-8")
    return path


def _cli_decide(path: Path, db: Path, **opts: str) -> int:
    args = ["decide", str(path), "--audit-db", str(db)]
    for key, value in opts.items():
        args += [f"--{key}", value]
    return cli.main(args)


def test_cli_decide_records_pending_and_decision(tmp_path: Path, db: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    packet = _packet()
    code = _cli_decide(_packet_file(tmp_path, packet), db, action="QUARANTINE", reason="Hold pending CoA.",
                       reviewer=REVIEWER)
    assert code == cli.EXIT_OK
    c = audit.connect(db)
    records = audit.read_all(c)
    c.close()
    assert [r.kind for r in records] == [AuditKind.PACKET_PENDING, AuditKind.DECISION]
    assert records[1].payload["reason"] == "Hold pending CoA."
    assert records[1].packet_hash == packet_hash(packet)
    assert cli.main(["audit", "verify", "--audit-db", str(db)]) == cli.EXIT_OK


@pytest.mark.parametrize("missing", ["action", "reason", "reviewer"])
def test_cli_decide_requires_every_human_option(tmp_path: Path, db: Path, missing: str) -> None:
    opts = {"action": "RECALL", "reason": "Patients received it.", "reviewer": REVIEWER}
    del opts[missing]
    with pytest.raises(SystemExit) as exc:
        _cli_decide(_packet_file(tmp_path, _packet()), db, **opts)
    assert exc.value.code == cli.EXIT_USAGE
    assert not db.exists()


def test_cli_decide_blank_reason_writes_no_decision(tmp_path: Path, db: Path) -> None:
    code = _cli_decide(_packet_file(tmp_path, _packet()), db, action="RECALL", reason="  ", reviewer=REVIEWER)
    assert code == cli.EXIT_ERROR
    c = audit.connect(db)
    kinds = [r.kind for r in audit.read_all(c)]
    c.close()
    assert AuditKind.DECISION not in kinds


def test_cli_decide_rejects_a_file_that_is_not_a_packet(tmp_path: Path, db: Path) -> None:
    path = tmp_path / "packet.json"
    path.write_text(json.dumps({"status": "SUBMITTED"}), encoding="utf-8")
    assert _cli_decide(path, db, action="RECALL", reason="x", reviewer=REVIEWER) == cli.EXIT_ERROR


def test_cli_decide_twice_is_refused(tmp_path: Path, db: Path) -> None:
    path = _packet_file(tmp_path, _packet())
    assert _cli_decide(path, db, action="RECALL", reason="First.", reviewer=REVIEWER) == cli.EXIT_OK
    assert _cli_decide(path, db, action="CLOSE", reason="Second.", reviewer=REVIEWER) == cli.EXIT_ERROR
