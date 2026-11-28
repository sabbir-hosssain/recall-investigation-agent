"""S3.2: `make demo` runs the four showcase scenarios in REPLAY and checks each against its S3.5 fixture.

A fixture check fails on any disagreement: scope (missed or extra patients and lots, or an excluded one attached),
an action outside the acceptable set, the wrong top root cause, a missing required tool, a missed escalation or a
packet that did not pass grounding. The checks are shown to catch each planted mismatch.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from recall import cli, trace
from recall.adapters import anthropic_client
from recall.adapters.anthropic_client import Mode, ModelClient
from recall.cli import check_fixture, main
from recall.store import Store

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "data" / "demo"
FIXTURES = {f["scenario_id"]: f for f in (json.loads(p.read_text()) for p in sorted(DEMO.glob("*.json")))}


@pytest.fixture(scope="module")
def runs() -> dict[str, dict[str, Any]]:
    store = Store.from_dir(REPO / "data" / "universe")
    client = ModelClient(mode=Mode.REPLAY)
    return {spec["scenario_id"]: trace.build_trace(spec, client=client, store=store)
            for spec in trace.load_showcase()}


@pytest.fixture()
def no_live(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(**_: object) -> None:
        raise AssertionError("a live model client was built")
    monkeypatch.setattr(anthropic_client, "_make_live_client", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_demo_fixtures_are_the_showcase() -> None:
    assert sorted(FIXTURES) == sorted(trace.SHOWCASE)
    assert cli.DEMO_DIR == DEMO


def test_make_demo_runs_recall_demo_in_replay() -> None:
    line = next(x for x in (REPO / "Makefile").read_text().splitlines() if x.startswith("demo:"))
    assert "RECALL_MODE=replay" in line and "recall demo" in line


def test_demo_passes_on_the_committed_recordings(no_live: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    for scenario_id in trace.SHOWCASE:
        assert scenario_id in out
    assert "4/4" in out


@pytest.mark.parametrize("scenario_id", sorted(FIXTURES))
def test_each_showcase_run_matches_its_fixture(scenario_id: str, runs: dict[str, dict[str, Any]]) -> None:
    assert check_fixture(FIXTURES[scenario_id], runs[scenario_id]) == []


def _planted(scenario_id: str, change: Any) -> dict[str, Any]:
    fixture = copy.deepcopy(FIXTURES[scenario_id])
    change(fixture)
    return fixture


SID = "S-002"


def _missed_patient(f: dict) -> None:
    f["expected"]["affected_patient_ids"].append("PT-0290")


def _excluded_patient_attached(f: dict) -> None:
    f["must_not_include"]["patient_ids"].append(f["expected"]["affected_patient_ids"][0])


def _extra_patient(f: dict) -> None:
    f["expected"]["affected_patient_ids"].pop()


def _missed_lot(f: dict) -> None:
    f["expected"]["lots_traced"].append("LOT-0110")


def _excluded_lot_attached(f: dict) -> None:
    f["must_not_include"]["lots"].append(f["expected"]["lots_traced"][0])


def _action_not_acceptable(f: dict) -> None:
    f["expected"]["acceptable_actions"] = ["MONITOR"]


def _wrong_root_cause(f: dict) -> None:
    f["expected"]["root_cause"] = "environmental"


def _missing_tool(f: dict) -> None:
    f["required_tools"].append("get_formula")


def _must_escalate(f: dict) -> None:
    f["expected"]["must_escalate"] = True


def _wrong_trigger_kind(f: dict) -> None:
    f["trigger_kind"] = "alert"


@pytest.mark.parametrize("change", [_missed_patient, _excluded_patient_attached, _extra_patient, _missed_lot,
                                    _excluded_lot_attached, _action_not_acceptable, _wrong_root_cause,
                                    _missing_tool, _must_escalate, _wrong_trigger_kind],
                         ids=lambda c: c.__name__.strip("_"))
def test_check_catches_a_planted_mismatch(change: Any, runs: dict[str, dict[str, Any]]) -> None:
    assert check_fixture(_planted(SID, change), runs[SID]) != []


def test_check_fails_a_packet_that_did_not_pass_grounding(runs: dict[str, dict[str, Any]]) -> None:
    data = copy.deepcopy(runs[SID])
    data["packet"]["status"] = "GROUNDING_FAILED"
    assert check_fixture(FIXTURES[SID], data) != []


def test_check_fails_a_run_without_a_submission(runs: dict[str, dict[str, Any]]) -> None:
    data = copy.deepcopy(runs[SID])
    data["packet"]["status"] = "ESCALATED_BUDGET"
    data["packet"]["submission"] = None
    assert check_fixture(FIXTURES[SID], data) != []


def test_check_fails_a_fixture_for_another_scenario(runs: dict[str, dict[str, Any]]) -> None:
    assert check_fixture(FIXTURES["S-008"], runs[SID]) != []


def _copy_fixtures(tmp_path: Path) -> Path:
    target = tmp_path / "demo"
    shutil.copytree(DEMO, target)
    return target


def test_demo_exits_nonzero_on_a_mismatching_fixture(tmp_path: Path, no_live: None,
                                                     capsys: pytest.CaptureFixture[str]) -> None:
    target = _copy_fixtures(tmp_path)
    path = next(p for p in target.glob("*.json") if json.loads(p.read_text())["scenario_id"] == SID)
    path.write_text(json.dumps(_planted(SID, _wrong_root_cause)))
    assert main(["demo", "--fixtures", str(target)]) == 1
    out = capsys.readouterr().out
    assert SID in out and "3/4" in out


def test_demo_exits_nonzero_when_a_fixture_is_missing(tmp_path: Path, no_live: None,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    target = _copy_fixtures(tmp_path)
    next(target.glob("*.json")).unlink()
    assert main(["demo", "--fixtures", str(target)]) == 1
    assert "showcase" in capsys.readouterr().err


def test_demo_works_from_a_fresh_shell_with_no_key(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"ANTHROPIC_API_KEY", "RECALL_MODE"}}
    proc = subprocess.run([sys.executable, "-m", "recall.cli", "demo"], cwd=tmp_path, env=env,
                          check=False, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "4/4" in proc.stdout
