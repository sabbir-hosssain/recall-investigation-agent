"""`recall` command line.

`recall decide <packet.json> --action A --reason "..." --reviewer NAME` logs the packet as pending (if it is not
already in the log) and appends the quality pharmacist's decision. Every option is required; nothing is decided
by default.
`recall audit verify` recomputes the audit hash chain and reports the first broken link.
"""

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from recall import audit
from recall.decision import DecisionAction, DecisionError, decide, log_pending
from recall.packet import Packet

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2  # argparse's own exit code for a bad or missing argument
EXIT_CHAIN_BROKEN = 3


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="recall", description="Recall investigation (synthetic demo).")
    commands = parser.add_subparsers(dest="command", required=True)
    dec = commands.add_parser("decide", help="Record a quality pharmacist's decision on a packet.")
    dec.add_argument("packet", type=Path, help="Packet JSON file, as assembled by code.")
    dec.add_argument("--action", required=True, choices=[a.value for a in DecisionAction])
    dec.add_argument("--reason", required=True, help="Why (required, not blank).")
    dec.add_argument("--reviewer", required=True, help="Who decides (required, not blank).")
    dec.add_argument("--audit-db", type=Path, default=None, help="Audit SQLite file (default: config.toml).")
    audit_cmd = commands.add_parser("audit", help="Audit log commands.")
    audit_commands = audit_cmd.add_subparsers(dest="audit_command", required=True)
    verify = audit_commands.add_parser("verify", help="Recompute the hash chain; report the first broken link.")
    verify.add_argument("--audit-db", type=Path, default=None, help="Audit SQLite file (default: config.toml).")
    return parser


def _decide(args: argparse.Namespace) -> int:
    try:
        packet = Packet.model_validate_json(args.packet.read_bytes())
    except OSError as error:
        print(f"error: cannot read {args.packet}: {error}", file=sys.stderr)
        return EXIT_ERROR
    except ValidationError as error:
        print(f"error: {args.packet} is not a packet ({error.error_count()} errors)", file=sys.stderr)
        return EXIT_ERROR
    conn = audit.connect(args.audit_db)
    try:
        pending = log_pending(conn, packet)
        record = decide(conn, packet_hash=pending.packet_hash, action=args.action, reason=args.reason,
                        reviewer=args.reviewer)
    except (DecisionError, ValidationError) as error:
        print(f"error: decision not recorded: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    print(f"Packet:   {pending.packet_hash} (pending at seq {pending.seq})")
    print(f"Decision: {record.payload['action']} by {record.payload['reviewer']} at seq {record.seq}")
    return EXIT_OK


def _verify(args: argparse.Namespace) -> int:
    path = args.audit_db if args.audit_db is not None else audit.db_path()
    if not path.is_file():
        print(f"error: no audit log at {path}", file=sys.stderr)
        return EXIT_ERROR
    try:
        conn = audit.connect(path)
        try:
            result = audit.verify(conn)
        finally:
            conn.close()
    except sqlite3.DatabaseError as error:
        print(f"BROKEN: cannot read the audit log: {error}")
        return EXIT_CHAIN_BROKEN
    if result.ok:
        print(f"OK: {result.records} records, hash chain intact ({path})")
        return EXIT_OK
    print(f"BROKEN: first broken link at seq {result.broken_seq}: {result.reason}")
    print(f"        {result.records} records before it verify ({path})")
    return EXIT_CHAIN_BROKEN


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "decide":
        return _decide(args)
    return _verify(args)


if __name__ == "__main__":
    sys.exit(main())
