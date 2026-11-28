"""S2.8: variance across repeated runs. Disagreement on scope, action and root cause; LIVE never touches recordings.

Outcomes are built by hand, so each test pins a behaviour (what counts as a disagreement, what the results file
says), never a measured rate.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # `scoring` is a package at the repo root
from recall.adapters import anthropic_client
from recall.adapters.anthropic_client import Mode
from recall.adapters.cassette import sha256_hex
from scoring import run as scoring_run

CASSETTES = ROOT / "scoring" / "cassettes"
FIELDS = ("scope", "action", "root_cause")


def outcome(scenario: str = "S-900", run: int = 1, **kw: Any) -> scoring_run.Outcome:
    base = {"scenario_id": scenario, "category": "explicit_alert", "split": "dev", "run": run,
            "status": "SUBMITTED", "steps": 3, "action": "RECALL_CANDIDATE",
            "acceptable_actions": ["RECALL_CANDIDATE"], "expected_root_cause": "ingredient_potency",
            "root_cause": "ingredient_potency", "expected_patient_ids": ["PT-0001", "PT-0002"],
            "affected_patient_ids": ["PT-0001", "PT-0002"]}
    return scoring_run.Outcome(**{**base, **kw})


def three(scenario: str, **per_run: list[Any]) -> list[scoring_run.Outcome]:
    """Three runs of one scenario; each keyword gives that field's value in runs 1, 2 and 3."""
    return [outcome(scenario, run, **{k: v[run - 1] for k, v in per_run.items()}) for run in (1, 2, 3)]


# --- what counts as a disagreement ----------------------------------------------------------------------------------


def test_identical_runs_never_disagree() -> None:
    result = scoring_run.disagreements(three("S-001") + three("S-002"))
    for field in FIELDS:
        assert result[field].n == 2
        assert result[field].scenarios == []


def test_each_field_is_judged_on_its_own() -> None:
    outcomes = [
        *three("S-001", action=["RECALL_CANDIDATE", "QUARANTINE_LOTS", "RECALL_CANDIDATE"]),
        *three("S-002", root_cause=["ingredient_potency", "ingredient_potency", "undetermined"]),
        *three("S-003", affected_patient_ids=[["PT-0001"], ["PT-0001"], ["PT-0001", "PT-0002"]]),
        *three("S-004"),
    ]
    result = scoring_run.disagreements(outcomes)
    assert result["action"].scenarios == ["S-001"]
    assert result["root_cause"].scenarios == ["S-002"]
    assert result["scope"].scenarios == ["S-003"]
    assert all(result[f].n == 4 for f in FIELDS)


def test_scope_is_the_set_of_patients_not_their_order() -> None:
    outcomes = three("S-001", affected_patient_ids=[["PT-0001", "PT-0002"], ["PT-0002", "PT-0001"],
                                                    ["PT-0001", "PT-0002", "PT-0001"]])
    assert scoring_run.disagreements(outcomes)["scope"].scenarios == []


def test_a_failed_run_disagrees_with_completed_runs_on_every_field() -> None:
    outcomes = three("S-001")
    outcomes[2] = scoring_run.Outcome(**scoring_run._base({"scenario_id": "S-001", "category": "explicit_alert",
                                                           "split": "dev"}, 3), error="APIError: boom")
    result = scoring_run.disagreements(outcomes)
    assert all(result[f].scenarios == ["S-001"] for f in FIELDS)


def test_a_failed_run_with_an_empty_scope_still_differs_from_a_completed_empty_scope() -> None:
    done = three("S-001", affected_patient_ids=[[], [], []], expected_patient_ids=[[], [], []])
    failed = [done[0], done[1], done[2].model_copy(update={"error": "CallCapReached: cap", "affected_patient_ids": []})]
    assert scoring_run.disagreements(done)["scope"].scenarios == []
    assert scoring_run.disagreements(failed)["scope"].scenarios == ["S-001"]


def test_a_single_run_has_nothing_to_compare() -> None:
    result = scoring_run.disagreements([outcome("S-001"), outcome("S-002")])
    assert all(result[f].n == 0 for f in FIELDS)


def test_disagreement_rate_carries_a_wilson_interval() -> None:
    outcomes = [*three("S-001", action=["RECALL_CANDIDATE", "QUARANTINE_LOTS", "RECALL_CANDIDATE"]),
                *three("S-002"), *three("S-003"), *three("S-004")]
    action = scoring_run.disagreements(outcomes)["action"]
    assert (action.proportion.k, action.proportion.n) == (1, 4)
    lo, hi = action.proportion.interval
    assert 0 < lo < 0.25 < hi < 1


# --- accuracy per run, and whether it held in every run -------------------------------------------------------------


def test_accuracy_per_run_and_in_every_run() -> None:
    outcomes = [
        *three("S-001", root_cause=["ingredient_potency", "undetermined", "ingredient_potency"]),
        *three("S-002", action=["RECALL_CANDIDATE", "RECALL_CANDIDATE", "MONITOR"]),
        *three("S-003"),
    ]
    per_run = scoring_run.accuracy_by_run(outcomes)
    assert [(p.k, p.n) for p in per_run["Root-cause top-1"]] == [(3, 3), (2, 3), (3, 3)]
    assert [(p.k, p.n) for p in per_run["Action accuracy"]] == [(3, 3), (3, 3), (2, 3)]
    every = scoring_run.correct_in_every_run(outcomes)
    assert (every["Root-cause top-1"].k, every["Root-cause top-1"].n) == (2, 3)
    assert (every["Action accuracy"].k, every["Action accuracy"].n) == (2, 3)


# --- the results file -----------------------------------------------------------------------------------------------


def render(outcomes: list[scoring_run.Outcome], runs: int) -> str:
    return scoring_run.render(outcomes, [], mode="live", sha="abc1234", day="2026-11-28", runs=runs, calls=0)


def test_results_file_has_a_variance_section_with_intervals_when_runs_repeat() -> None:
    outcomes = [*three("S-001", action=["RECALL_CANDIDATE", "QUARANTINE_LOTS", "RECALL_CANDIDATE"]),
                *three("S-002")]
    text = render(outcomes, runs=3)
    section = text.split("## Variance across runs", 1)[1]
    for label in ("Scope", "Action", "Root cause"):
        assert f"| {label} |" in section
    action_row = next(line for line in section.splitlines() if line.startswith("| Action |"))
    assert "1/2 = 0.50 [" in action_row and "S-001" in action_row
    assert "QUARANTINE_LOTS" in section  # the per-run values of a disagreeing scenario are shown


def test_a_single_run_has_no_variance_section() -> None:
    assert "## Variance across runs" not in render([outcome("S-001")], runs=1)


@pytest.mark.parametrize("runs", [1, 3])
def test_every_results_file_discloses_the_gate_2_label_rule_and_corrections(runs: int) -> None:
    text = render([o for o in three("S-001")][:runs], runs=runs)
    assert "decisions/gate-2.md" in text
    for scenario in ("S-001", "S-005", "S-010", "S-030"):
        assert scenario in text.split("## Hard gates", 1)[0]


def test_score_with_repeated_identical_runs_reports_no_disagreement(tmp_path: Path) -> None:
    from test_scoring_run import fake_factory, investigator  # pytest puts tests/ on sys.path

    report = scoring_run.score("replay", runs=3, runner=investigator(), client_factory=fake_factory,
                               results_dir=tmp_path / "results", sha="abc1234", day="2026-11-28")
    result = scoring_run.disagreements(report.outcomes)
    assert all(result[f].n == len(report.outcomes) // 3 and result[f].scenarios == [] for f in FIELDS)
    assert "## Variance across runs" in report.path.read_text(encoding="utf-8")


# --- LIVE leaves the committed recordings byte-identical ------------------------------------------------------------


def _tree_digest(directory: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(directory.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(directory).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


class _FakeSdk:
    """Stands in for anthropic.Anthropic: answers every turn, no network."""

    def __init__(self, **_: Any) -> None:
        self.messages = self

    def create(self, **_: Any) -> SimpleNamespace:
        return SimpleNamespace(to_dict=lambda: {"content": [], "usage": {"input_tokens": 1, "output_tokens": 1}})


def test_live_scoring_through_the_default_client_writes_no_recording(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(anthropic_client, "_make_live_client", _FakeSdk)
    before = _tree_digest(CASSETTES)
    count_before = len(list(CASSETTES.rglob("*")))

    def runner(trigger_id: str, *, client: Any, store: Any) -> None:
        system = "system prompt"
        client.turn(prompt_hash=sha256_hex(system), system=system,
                    messages=[{"role": "user", "content": f"Trigger ID: {trigger_id}"}], tools=[])
        raise RuntimeError("scripted stop after one live turn")

    report = scoring_run.score("live", runs=3, max_calls=400, runner=runner,
                               client_factory=scoring_run.default_client_factory,
                               results_dir=tmp_path / "results", sha="abc1234", day="2026-11-28")
    assert report.calls == len(report.outcomes)  # every run reached the (fake) live model once
    assert len(list(CASSETTES.rglob("*"))) == count_before
    assert _tree_digest(CASSETTES) == before


def test_default_client_factory_honours_live_mode() -> None:
    assert scoring_run.default_client_factory(Mode.LIVE).mode is Mode.LIVE
