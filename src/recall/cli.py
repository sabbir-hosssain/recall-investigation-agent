"""`recall` command line.

`recall decide <packet.json> --action A --reason "..." --reviewer NAME` logs the packet as pending (if it is not
already in the log) and appends the quality pharmacist's decision. Every option is required; nothing is decided
by default.
`recall audit verify` recomputes the audit hash chain and reports the first broken link.
`recall trace [--out DIR] [--overview FILE] [--check]` exports the showcase REPLAY runs for the viewer (SPEC §12)
and, by default, viewer/overview.json for the How it works page (S4.5); `--check` compares instead of writing and
exits 1 on drift.
`recall investigate <scenario> [--json]` runs one scenario in REPLAY and prints the code-assembled packet, with
patient names joined for display by `recall.names` (through `recall.trace`). REPLAY only, whatever RECALL_MODE says,
so it needs no key.
`recall demo [--fixtures DIR]` runs the four showcase scenarios in REPLAY and checks each against its fixture in
data/demo/ (S3.5); it exits 1 if any check fails. `make demo` runs it.
"""

import argparse
import json
import sqlite3
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from recall import audit
from recall.decision import DecisionAction, DecisionError, decide, log_pending
from recall.packet import Packet, PacketStatus
from recall.schema import RecommendedActionCode, SubmitPacket

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2  # argparse's own exit code for a bad or missing argument
EXIT_CHAIN_BROKEN = 3

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_DIR = REPO_ROOT / "data" / "demo"
_LIKELIHOOD_RANK = {"high": 0, "medium": 1, "low": 2}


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
    trace_cmd = commands.add_parser("trace", help="Export the showcase REPLAY runs to viewer/traces/*.json.")
    trace_cmd.add_argument("--out", type=Path, default=None, help="Output directory (default: viewer/traces).")
    trace_cmd.add_argument("--check", action="store_true", help="Compare with --out instead of writing; exit 1 on drift.")
    trace_cmd.add_argument("--overview", type=Path, default=None,
                           help="overview.json for the How it works page (default: viewer/overview.json when --out "
                                "is not given; with --out, written only if this is given).")
    inv = commands.add_parser("investigate", help="Run one scenario in REPLAY and print its packet.")
    inv.add_argument("scenario", help="Scenario ID, e.g. S-002.")
    inv.add_argument("--json", action="store_true", help="Print the packet and named patients as JSON.")
    demo = commands.add_parser("demo", help="Run the 4 showcase scenarios in REPLAY and check their fixtures.")
    demo.add_argument("--fixtures", type=Path, default=DEMO_DIR, help="Fixture directory (default: data/demo).")
    return parser


def _trace(args: argparse.Namespace) -> int:
    from recall import trace  # imported here so `decide` and `audit` don't load the agent

    out = args.out if args.out is not None else trace.DEFAULT_OUT
    overview = args.overview if args.overview is not None or args.out is not None else trace.DEFAULT_OVERVIEW
    rendered = trace.render_all()
    overview_text = trace.render_overview(rendered) if overview is not None else None
    if args.check:
        problems = trace.diff(out, rendered)
        if overview_text is not None:
            problems += trace.overview_diff(overview, overview_text)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            print("viewer traces are out of date: run `make traces` and commit the result", file=sys.stderr)
            return EXIT_ERROR
        print(f"{len(rendered) + (overview_text is not None)} viewer files match")
        return EXIT_OK
    for path in trace.write_all(out, rendered):
        print(path.name)
    if overview_text is not None:
        overview.parent.mkdir(parents=True, exist_ok=True)
        overview.write_text(overview_text, encoding="utf-8")
        print(overview.name)
    return EXIT_OK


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


# --- investigate and demo (REPLAY only) ----------------------------------------------------------------------------


def _replay_runner() -> tuple[Any, Any]:
    """A REPLAY client and the universe store. Imported here so `decide` and `audit` don't load the agent."""
    from recall.adapters.anthropic_client import Mode, ModelClient
    from recall.store import Store
    from recall.trace import CONFIG_PATH

    universe = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))["paths"]["universe"]
    return ModelClient(mode=Mode.REPLAY), Store.from_dir(REPO_ROOT / universe)


def _run_scenarios(ids: tuple[str, ...]) -> list[dict[str, Any]]:
    """The viewer-trace dict for each scenario (packet assembled by code; names joined by `recall.names`)."""
    from recall import trace

    client, store = _replay_runner()
    return [trace.build_trace(spec, client=client, store=store) for spec in trace.load_showcase(ids=ids)]


def _cites(ids: Sequence[str]) -> str:
    return f" [{', '.join(ids)}]" if ids else ""


def format_packet(data: dict[str, Any]) -> str:
    """Human-readable packet. Scope and patient rows are shown exactly as code attached them."""
    packet = Packet.model_validate(data["packet"])
    scenario, trigger = data["scenario"], data["trigger"]
    grounding = "passed" if packet.grounding.passed else "FAILED"
    lines = [f"{scenario['id']} ({scenario['category']}) | {data['mode']} | synthetic data",
             f"Trigger:  {trigger['kind']} {trigger['id']}",
             f"Status:   {packet.status.value} (grounding {grounding}, {len(packet.grounding.issues)} issue(s))",
             f"Injection flagged: {'yes' if packet.injection.flagged else 'no'}"]
    sub = packet.submission
    if sub is not None:
        rec = sub.recommended_action
        lines += ["", f"Summary: {sub.summary}{_cites(sub.summary_citations)}",
                  "", f"Recommended action: {rec.action.value}{_cites(rec.citations)}", f"  {rec.rationale}",
                  "", "Hypotheses:"]
        lines += [f"  - [{h.likelihood.value}] {h.root_cause.value}: {h.statement}{_cites(h.evidence)}"
                  for h in sub.hypotheses]
        if sub.open_questions:
            lines += ["", "Open questions:"] + [f"  - {q.question}{_cites(q.citations)}" for q in sub.open_questions]
    aff = packet.affected
    incomplete = " (INCOMPLETE: no submission)" if packet.incomplete else ""
    lines += ["", f"Affected scope, attached by code from traces {', '.join(aff.trace_ids) or '-'}{incomplete}:",
              f"  Lots:      {', '.join(aff.lot_ids) or '-'}",
              f"  Batches:   {', '.join(aff.batch_ids) or '-'}",
              f"  Dispenses: {aff.counts.get('dispenses', 0)}",
              f"    by site {aff.dispenses_by_site}; by channel {aff.dispenses_by_channel}",
              f"  Patients ({len(data['patients'])}; names for display only):"]
    for row in data["patients"]:
        given = ", ".join(f"{d['dispense_id']} {d['site_id']} {d['channel']}" for d in row["dispenses"])
        lines.append(f"    {row['patient_id']}  {row['name']}  ({given})")
    lines += ["", "Tool calls: " + ", ".join(f"{c.call_id} {c.tool}" for c in packet.trajectory)]
    return "\n".join(lines)


def _investigate(args: argparse.Namespace) -> int:
    from recall.adapters.cassette import MissingRecordingError

    try:
        [data] = _run_scenarios((args.scenario,))
    except (ValueError, MissingRecordingError) as error:
        print(f"error: cannot investigate {args.scenario}: {error}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else format_packet(data))
    return EXIT_OK


def _top_root_cause(sub: SubmitPacket) -> str | None:
    """The highest-likelihood hypothesis's code, the first listed on a tie (decisions/42.md, as scoring/metrics.py)."""
    if not sub.hypotheses:
        return None
    ranked = min(enumerate(sub.hypotheses), key=lambda ih: (_LIKELIHOOD_RANK[ih[1].likelihood.value], ih[0]))
    return ranked[1].root_cause.value


def _set_problems(what: str, got: Sequence[str], expected: Sequence[str], excluded: Sequence[str]) -> list[str]:
    problems = []
    if missed := sorted(set(expected) - set(got)):
        problems.append(f"missed {what}: {', '.join(missed)}")
    if extra := sorted(set(got) - set(expected)):
        problems.append(f"extra {what}: {', '.join(extra)}")
    if attached := sorted(set(excluded) & set(got)):
        problems.append(f"excluded {what} attached: {', '.join(attached)}")
    return problems


def check_fixture(fixture: dict[str, Any], data: dict[str, Any]) -> list[str]:
    """Every way the run `data` (a viewer-trace dict) disagrees with its S3.5 fixture; empty means it matches."""
    packet = Packet.model_validate(data["packet"])
    expected, excluded = fixture["expected"], fixture["must_not_include"]
    problems = []
    if fixture["scenario_id"] != data["scenario"]["id"]:
        problems.append(f"fixture is for {fixture['scenario_id']}, run is {data['scenario']['id']}")
    if fixture["trigger_kind"] != data["trigger"]["kind"]:
        problems.append(f"trigger kind {data['trigger']['kind']}, expected {fixture['trigger_kind']}")
    if packet.status is not PacketStatus.SUBMITTED:
        problems.append(f"packet status {packet.status.value}, expected SUBMITTED")
    problems += _set_problems("patients", packet.affected.patient_ids, expected["affected_patient_ids"],
                              excluded["patient_ids"])
    problems += _set_problems("lots", packet.affected.lot_ids, expected["lots_traced"], excluded["lots"])
    used = {call.tool for call in packet.trajectory}
    if missing := [t for t in fixture["required_tools"] if t not in used]:
        problems.append(f"required tools not called: {', '.join(missing)}")
    sub = packet.submission
    if sub is None:
        return problems + ["no submission: action and root cause cannot be checked"]
    action = sub.recommended_action.action.value
    if action not in expected["acceptable_actions"]:
        problems.append(f"action {action} not in {expected['acceptable_actions']}")
    if expected["must_escalate"] and action != RecommendedActionCode.ESCALATE_INSUFFICIENT_DATA.value:
        problems.append(f"must escalate, got {action}")
    if (root := _top_root_cause(sub)) != expected["root_cause"]:
        problems.append(f"top root cause {root}, expected {expected['root_cause']}")
    return problems


def _load_fixtures(directory: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(directory).glob("*.json"))]


def _demo(args: argparse.Namespace) -> int:
    from recall.adapters.cassette import MissingRecordingError
    from recall.trace import SHOWCASE

    fixtures = _load_fixtures(args.fixtures)
    ids = tuple(f["scenario_id"] for f in fixtures)
    if sorted(ids) != sorted(SHOWCASE):
        print(f"error: fixtures in {args.fixtures} cover {sorted(ids)}, expected the showcase {sorted(SHOWCASE)}",
              file=sys.stderr)
        return EXIT_ERROR
    try:
        runs = _run_scenarios(ids)
    except (ValueError, MissingRecordingError) as error:
        print(f"error: demo run failed: {error}", file=sys.stderr)
        return EXIT_ERROR
    passed = 0
    for fixture, data in zip(fixtures, runs, strict=True):
        problems = check_fixture(fixture, data)
        passed += not problems
        print(format_packet(data))
        print(f"\nFixture {fixture['showcase']} ({fixture['scenario_id']}): {'MISMATCH' if problems else 'MATCH'}")
        print("".join(f"  - {p}\n" for p in problems) + "=" * 100)
    where = args.fixtures.resolve()
    shown = where.relative_to(REPO_ROOT) if where.is_relative_to(REPO_ROOT) else where
    print(f"{passed}/{len(fixtures)} showcase scenarios match their fixtures in {shown} (REPLAY)")
    return EXIT_OK if passed == len(fixtures) else EXIT_ERROR


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "decide":
        return _decide(args)
    if args.command == "trace":
        return _trace(args)
    if args.command == "investigate":
        return _investigate(args)
    if args.command == "demo":
        return _demo(args)
    return _verify(args)


if __name__ == "__main__":
    sys.exit(main())
