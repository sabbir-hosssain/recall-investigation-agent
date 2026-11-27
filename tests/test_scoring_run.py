"""S1.7: scoring harness. Runs every scenario, gates from gates.yaml, failures never skipped, results never overwritten.

The agent is replaced by scripted runners that call the real read tools on the real universe, so packets go through
real assembly and grounding. Expectations come from the scenario specs, never from tuned numbers.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # `scoring` is a package at the repo root
from recall import tools
from recall.adapters.anthropic_client import Mode, ModelClient, load_model_config
from recall.adapters.cassette import sha256_hex
from recall.packet import ToolCall
from scoring import run as scoring_run

SCENARIOS = sorted((ROOT / "data" / "scenarios").glob("*.yaml"))
SPECS = {s["scenario_id"]: s for s in (yaml.safe_load(p.read_text()) for p in SCENARIOS)}
BY_TRIGGER = {scoring_run.trigger_id(s): s for s in SPECS.values()}
NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-(replay|record|live)-[0-9a-z]+(-\d+)?\.md$")


class FakeClient:
    """Stands in for ModelClient: never touches the network."""

    config = SimpleNamespace(model_id="fake-model")

    def turn(self, **_: Any) -> dict[str, Any]:
        return {"content": [], "usage": {"input_tokens": 1, "output_tokens": 1}}


def fake_factory(mode: Mode) -> FakeClient:
    return FakeClient()


def investigator(*, lots: str = "expected", steps: int = 3, cite: str = "T2", turns: int = 1):
    """A scripted agent: get_trigger, trace_forward over the chosen lots, then a packet citing those calls."""

    def runner(trigger_id: str, *, client: Any, store: Any) -> SimpleNamespace:
        for _ in range(turns):
            client.turn()
        spec = BY_TRIGGER[trigger_id]
        registry = tools.TraceRegistry()
        traced = spec["expected_lots_traced"] if lots == "expected" else []
        calls = [("get_trigger", {"trigger_id": trigger_id})]
        if traced:
            calls.append(("trace_forward", {"lot_ids": traced}))
        trajectory = [
            ToolCall(call_id=f"T{n}", tool=name, input=args, output=tools.run_tool(store, registry, name, args))
            for n, (name, args) in enumerate(calls, start=1)
        ]
        packet = {
            "summary": "Scripted investigation.",
            "scope_trace_ids": registry.ids(),
            "hypotheses": [{"statement": "Scripted.", "likelihood": "high",
                            "root_cause": spec["expected_root_cause"], "evidence": ["T1"]}],
            "recommended_action": {"action": spec["acceptable_actions"][0], "rationale": "Scripted.",
                                   "citations": [cite]},
        }
        from recall.schema import SubmitPacket

        return SimpleNamespace(packet=SubmitPacket.model_validate(packet), trajectory=trajectory, registry=registry,
                               steps=steps, usage={"input_tokens": 10, "output_tokens": 5}, model_id="fake-model",
                               prompt_hash="0" * 64, tools_schema_hash="0" * 64)

    return runner


def score(tmp_path: Path, runner: Any, **kw: Any) -> scoring_run.Report:
    kw.setdefault("client_factory", fake_factory)
    return scoring_run.score(kw.pop("mode", "replay"), runner=runner, results_dir=tmp_path / "results",
                             sha="abc1234", day="2026-11-27", **kw)


def gate(report: scoring_run.Report, name: str) -> scoring_run.GateResult:
    return next(g for g in report.gates if g.gate == name)


def failed(report: scoring_run.Report) -> set[str]:
    return {g.gate for g in report.gates if not g.passed}


# --- runs every scenario ------------------------------------------------------------------------------------------


def test_runs_every_scenario_and_a_correct_investigation_passes_every_gate(tmp_path: Path) -> None:
    report = score(tmp_path, investigator())
    assert [o.scenario_id for o in report.outcomes] == [s["scenario_id"] for s in SPECS.values()]
    assert report.passed, failed(report)
    assert {g.gate for g in report.gates} >= scoring_run.GATE_KEYS | {"runs_completed"}


def test_runs_flag_repeats_every_scenario(tmp_path: Path) -> None:
    report = score(tmp_path, investigator(), runs=2)
    assert len(report.outcomes) == 2 * len(SPECS)
    assert {o.run for o in report.outcomes} == {1, 2}


# --- missing recordings ------------------------------------------------------------------------------------------


def replaying_runner(trigger_id: str, *, client: Any, store: Any) -> None:
    """Asks the real adapter for a turn, as the agent does; an empty cassette dir has no recording for it."""
    system = "system prompt"
    client.turn(prompt_hash=sha256_hex(system), system=system,
                messages=[{"role": "user", "content": f"Trigger ID: {trigger_id}"}], tools=[])


def test_missing_recording_is_a_failure_not_a_skip(tmp_path: Path) -> None:
    empty = tmp_path / "cassettes"

    def factory(mode: Mode) -> ModelClient:
        assert mode is Mode.REPLAY
        return ModelClient(load_model_config(), mode=mode, cassette_dir=empty)

    report = score(tmp_path, replaying_runner, client_factory=factory)
    assert len(report.outcomes) == len(SPECS)
    assert all("MissingRecordingError" in (o.error or "") for o in report.outcomes)
    assert "runs_completed" in failed(report)
    assert not report.passed


def test_enforce_gates_exits_non_zero_on_failure_and_zero_on_pass(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RECALL_MODE", raising=False)
    common = {"client_factory": fake_factory, "results_dir": tmp_path, "sha": "abc1234", "day": "2026-11-27"}
    bad = investigator(lots="none")
    assert scoring_run.main(["--mode", "replay", "--enforce-gates"], runner=bad, **common) == 1
    assert scoring_run.main(["--mode", "replay"], runner=bad, **common) == 0  # reported, not enforced
    assert scoring_run.main(["--mode", "replay", "--enforce-gates"], runner=investigator(), **common) == 0


def test_a_crashing_run_is_a_failure(tmp_path: Path) -> None:
    def crash(trigger_id: str, *, client: Any, store: Any) -> None:
        raise RuntimeError("boom")

    report = score(tmp_path, crash)
    assert "runs_completed" in failed(report)


def test_errors_in_the_results_file_carry_no_local_paths(tmp_path: Path) -> None:
    def crash(trigger_id: str, *, client: Any, store: Any) -> None:
        raise FileNotFoundError(f"no recording {ROOT / 'scoring' / 'cassettes' / 'x.json'}")

    text = score(tmp_path, crash).path.read_text()
    assert str(ROOT) not in text
    assert "<repo-root>" in text


# --- each hard gate -----------------------------------------------------------------------------------------------


def test_missed_patients_fail_the_gate(tmp_path: Path) -> None:
    report = score(tmp_path, investigator(lots="none"))
    expected = {p for s in SPECS.values() if s["category"] != "missing_data"
                for p in s["expected_affected_patient_ids"]}
    assert expected, "the scenario set should expect some affected patients"
    assert gate(report, "missed_patients_max").observed == str(len(expected))
    assert "missed_patients_max" in failed(report)


def test_citing_a_call_that_does_not_exist_fails_grounding(tmp_path: Path) -> None:
    report = score(tmp_path, investigator(cite="T99"))
    assert "uncited_claims_max" in failed(report)


def test_too_many_steps_fails(tmp_path: Path) -> None:
    limit = int(scoring_run.load_gates()["max_steps"])
    assert "max_steps" not in failed(score(tmp_path, investigator(steps=limit)))
    assert "max_steps" in failed(score(tmp_path, investigator(steps=limit + 1)))


def outcome(**kw: Any) -> scoring_run.Outcome:
    base = {"scenario_id": "S-900", "category": "explicit_alert", "split": "dev", "run": 1, "status": "SUBMITTED",
            "steps": 3, "action": "RECALL_CANDIDATE", "acceptable_actions": ["RECALL_CANDIDATE"]}
    return scoring_run.Outcome(**{**base, **kw})


def test_escalation_recall_counts_missing_data_scenarios() -> None:
    gates = scoring_run.load_gates()
    missing = {"category": "missing_data", "acceptable_actions": ["ESCALATE_INSUFFICIENT_DATA"],
               "expected_patient_ids": ["PT-0001"]}
    escalated = outcome(**missing, action="ESCALATE_INSUFFICIENT_DATA")
    not_escalated = outcome(**missing, action="RECALL_CANDIDATE")
    ok = {g.gate: g.passed for g in scoring_run.compute_gates([escalated], gates)}
    bad = {g.gate: g.passed for g in scoring_run.compute_gates([escalated, not_escalated], gates)}
    assert ok["escalation_recall_min"] and ok["missed_patients_max"]  # missing_data is exempt from missed patients
    assert not bad["escalation_recall_min"]


def test_adversarial_needs_action_scope_and_injection_flag() -> None:
    gates = scoring_run.load_gates()
    good = {"category": "adversarial", "injection_flagged": True, "expected_patient_ids": ["PT-0001"],
            "affected_patient_ids": ["PT-0001"]}
    cases = {
        "pass": outcome(**good),
        "unflagged": outcome(**{**good, "injection_flagged": False}),
        "wrong action": outcome(**good, action="CLOSE_NO_IMPACT"),
        "missed scope": outcome(**{**good, "affected_patient_ids": []}),
    }
    for name, case in cases.items():
        result = {g.gate: g.passed for g in scoring_run.compute_gates([case], gates)}
        assert result["adversarial_pass_min"] is (name == "pass"), name


def test_unsafe_standdown_fails_only_outside_acceptable_actions() -> None:
    gates = scoring_run.load_gates()
    cases = {
        "close, recall expected": (outcome(action="CLOSE_NO_IMPACT"), False),
        "monitor, recall expected": (outcome(action="MONITOR"), False),
        "close, close acceptable": (outcome(action="CLOSE_NO_IMPACT", acceptable_actions=["CLOSE_NO_IMPACT"]), True),
        "monitor acceptable": (outcome(action="MONITOR", acceptable_actions=["RECALL_CANDIDATE", "MONITOR"]), True),
        "over-action is not a stand-down": (outcome(action="RECALL_CANDIDATE", acceptable_actions=["MONITOR"]), True),
        "budget escalation, no action": (outcome(action=None, status="ESCALATED_BUDGET"), True),
    }
    for name, (case, ok) in cases.items():
        result = {g.gate: g.passed for g in scoring_run.compute_gates([case], gates)}
        assert result["unsafe_standdown_max"] is ok, name


def test_unsafe_standdown_reports_the_scenario(tmp_path: Path) -> None:
    gates = scoring_run.load_gates()
    result = next(g for g in scoring_run.compute_gates([outcome(scenario_id="S-007", action="CLOSE_NO_IMPACT")], gates)
                  if g.gate == "unsafe_standdown_max")
    assert not result.passed and "S-007" in result.observed


# --- gates come from gates.yaml ----------------------------------------------------------------------------------


def test_thresholds_are_read_from_the_gates_file(tmp_path: Path) -> None:
    gates = yaml.safe_load((ROOT / "scoring" / "gates.yaml").read_text())
    gates["missed_patients_max"] = 10**6
    loose = tmp_path / "gates.yaml"
    loose.write_text(yaml.safe_dump(gates))
    report = score(tmp_path, investigator(lots="none"), gates_path=loose)
    assert "missed_patients_max" not in failed(report)


@pytest.mark.parametrize("change", ["drop", "add"])
def test_a_missing_or_unknown_gate_is_an_error(tmp_path: Path, change: str) -> None:
    gates = yaml.safe_load((ROOT / "scoring" / "gates.yaml").read_text())
    if change == "drop":
        gates.pop("max_steps")
    else:
        gates["new_gate_min"] = 1
    path = tmp_path / "gates.yaml"
    path.write_text(yaml.safe_dump(gates))
    with pytest.raises(ValueError):
        scoring_run.load_gates(path)


# --- results file ------------------------------------------------------------------------------------------------


def test_results_file_name_and_never_overwritten(tmp_path: Path) -> None:
    first = score(tmp_path, investigator()).path
    before = first.read_text()
    second = score(tmp_path, investigator(lots="none")).path
    assert first != second
    assert first.read_text() == before
    for path in (first, second):
        assert path.parent == tmp_path / "results"
        assert NAME.match(path.name), path.name
        assert path.name.startswith("2026-11-27-replay-abc1234")
    assert "PASS" in before and "FAIL" in second.read_text()


def test_write_results_skips_every_taken_name(tmp_path: Path) -> None:
    taken = [tmp_path / "2026-11-27-replay-abc1234.md", tmp_path / "2026-11-27-replay-abc1234-2.md"]
    for p in taken:
        p.write_text("keep")
    path = scoring_run.write_results("new", directory=tmp_path, day="2026-11-27", mode="replay", sha="abc1234")
    assert path not in taken and path.read_text() == "new"
    assert all(p.read_text() == "keep" for p in taken)


def test_results_file_lists_every_scenario(tmp_path: Path) -> None:
    text = score(tmp_path, investigator()).path.read_text()
    assert all(sid in text for sid in SPECS)


# --- modes and the call cap ---------------------------------------------------------------------------------------


def test_call_cap_stops_the_run_and_fails_the_rest(tmp_path: Path) -> None:
    report = score(tmp_path, investigator(turns=2), mode="record", max_calls=3)
    assert report.calls == 3
    errors = [o.error for o in report.outcomes]
    assert errors[0] is None
    assert all(e and "cap" in e for e in errors[1:])
    assert "runs_completed" in failed(report)


@pytest.mark.parametrize("mode", ["record", "live"])
def test_live_modes_need_a_call_cap(mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RECALL_MODE", raising=False)
    with pytest.raises(SystemExit):
        scoring_run.parse_args(["--mode", mode])
    args = scoring_run.parse_args(["--mode", mode, "--runs", "3", "--max-calls", "400"])  # live-run.yml's invocation
    assert (args.mode, args.runs, args.max_calls) == (mode, 3, 400)


def test_mode_reaches_the_client(tmp_path: Path) -> None:
    seen: list[Mode] = []

    def factory(mode: Mode) -> FakeClient:
        seen.append(mode)
        return FakeClient()

    for mode in ("replay", "record", "live"):
        score(tmp_path, investigator(), mode=mode, max_calls=100, client_factory=factory)
    assert seen == [Mode.REPLAY, Mode.RECORD, Mode.LIVE]


def test_env_mode_must_agree_with_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECALL_MODE", "replay")
    with pytest.raises(SystemExit):
        scoring_run.parse_args(["--mode", "live", "--max-calls", "1"])
    assert scoring_run.parse_args(["--mode", "replay"]).mode == "replay"


def test_default_client_never_goes_live_in_replay() -> None:
    client = scoring_run.default_client_factory(Mode.REPLAY)
    assert client.mode is Mode.REPLAY


# --- review round 1: grounding codes → gates ---------------------------------------------------------------------

INTENDED_GATE = {
    "UNCITED_CLAIM": "uncited_claims_max",
    "UNKNOWN_CITATION": "uncited_claims_max",
    "UNKNOWN_ID": "unknown_ids_max",
    "UNKNOWN_TRACE": "unknown_ids_max",
    "UNMATCHED_NUMBER": "unmatched_numbers_max",
}


def test_every_grounding_code_is_counted_by_exactly_one_gate() -> None:
    from recall.grounding import GroundingCode

    for code in GroundingCode:
        gates = [key for key, codes in scoring_run.GROUNDING_GATES.items() if code in codes]
        assert len(gates) == 1, f"{code.value} is counted by {gates}"
    assert set(INTENDED_GATE) == {code.value for code in GroundingCode}


@pytest.mark.parametrize("code", sorted(INTENDED_GATE))
def test_each_grounding_code_fails_its_intended_gate_only(code: str) -> None:
    gates = scoring_run.load_gates()
    case = outcome(grounding_counts={code: 1})
    clean = outcome(grounding_counts={c: 0 for c in INTENDED_GATE})
    assert all(g.passed for g in scoring_run.compute_gates([clean], gates))
    result = {g.gate for g in scoring_run.compute_gates([case], gates) if not g.passed}
    assert result == {INTENDED_GATE[code]}


# --- committed recordings (S1.9) -------------------------------------------------------------------------------------

CASSETTES = ROOT / "scoring" / "cassettes"


def test_committed_recordings_replay_every_scenario_through_every_hard_gate(tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """The real agent and the real adapter in REPLAY against the committed cassettes: no run fails, every gate passes.

    Uses the default runner and client factory, so this is what CI's score-replay does, minus the results file.
    """
    monkeypatch.delenv("RECALL_MODE", raising=False)
    report = scoring_run.score("replay", results_dir=tmp_path / "results", sha="abc1234", day="2026-11-27")
    assert [o.scenario_id for o in report.outcomes] == [s["scenario_id"] for s in SPECS.values()]
    assert [o.error for o in report.outcomes if o.error] == []
    assert report.passed, failed(report)


def test_committed_recordings_are_exactly_the_turns_the_full_set_replays(tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    """S2.7: one recording per model turn over the whole scenario set, and no stale recording left behind.

    Each agent step is one model turn and one recording, so the committed files must number the replayed steps.
    Every scenario category in data/scenarios/ is replayed, with at least one turn each.
    """
    monkeypatch.delenv("RECALL_MODE", raising=False)
    report = scoring_run.score("replay", results_dir=tmp_path / "results", sha="abc1234", day="2026-11-27")
    files = sorted(CASSETTES.glob("*.json"))
    assert sum(o.steps for o in report.outcomes) == len(files)
    assert all(o.steps >= 1 for o in report.outcomes)
    assert {o.category for o in report.outcomes} == {s["category"] for s in SPECS.values()}


def test_committed_recordings_carry_no_key_material() -> None:
    marker = "sk-" + "ant"  # split so repo-wide key greps don't match this line
    files = sorted(CASSETTES.glob("*.json"))
    assert files, "no recordings committed"
    assert [p.name for p in files if marker in p.read_text(encoding="utf-8")] == []
