"""S2.6: reported metrics (Wilson intervals, per split and category, agent vs baseline) and per-split hard gates.

Expectations come from the scenario specs, SPEC §9/§10 and arithmetic identities, never from tuned numbers: a test
here should still pass after the next prompt version, re-record or scenario added.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # `scoring` is a package at the repo root
from recall import tools
from recall.adapters.anthropic_client import Mode
from recall.packet import ToolCall
from recall.schema import SubmitPacket
from scoring import metrics
from scoring import run as scoring_run

SPECS = [yaml.safe_load(p.read_text()) for p in sorted((ROOT / "data" / "scenarios").glob("*.yaml"))]
BY_TRIGGER = {scoring_run.trigger_id(s): s for s in SPECS}


class FakeClient:
    config = SimpleNamespace(model_id="fake-model")

    def turn(self, **_: Any) -> dict[str, Any]:
        return {"content": [], "usage": {"input_tokens": 1, "output_tokens": 1}}


def fake_factory(mode: Mode) -> FakeClient:
    return FakeClient()


def perfect(trigger_id: str, *, client: Any, store: Any) -> SimpleNamespace:
    """A scripted agent that traces the labelled lots and submits the labelled root cause and first acceptable action."""
    spec = BY_TRIGGER[trigger_id]
    registry = tools.TraceRegistry()
    calls = [("get_trigger", {"trigger_id": trigger_id})]
    if spec["expected_lots_traced"]:
        calls.append(("trace_forward", {"lot_ids": spec["expected_lots_traced"]}))
    trajectory = [ToolCall(call_id=f"T{n}", tool=name, input=args, output=tools.run_tool(store, registry, name, args))
                  for n, (name, args) in enumerate(calls, start=1)]
    packet = SubmitPacket.model_validate({
        "summary": "Scripted.",
        "scope_trace_ids": registry.ids(),
        "hypotheses": [{"statement": "Scripted.", "likelihood": "high", "root_cause": spec["expected_root_cause"],
                        "evidence": ["T1"]}],
        "recommended_action": {"action": spec["acceptable_actions"][0], "rationale": "Scripted.",
                               "citations": ["T1"]},
    })
    return SimpleNamespace(packet=packet, trajectory=trajectory, registry=registry, steps=2,
                           usage={"input_tokens": 100, "output_tokens": 20}, model_id="fake-model",
                           prompt_hash="0" * 64, tools_schema_hash="0" * 64)


def score(tmp_path: Path, runner: Any = perfect, **kw: Any) -> scoring_run.Report:
    kw.setdefault("client_factory", fake_factory)
    return scoring_run.score("replay", runner=runner, results_dir=tmp_path / "results", sha="abc1234",
                             day="2026-11-27", **kw)


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> scoring_run.Report:
    return score(tmp_path_factory.mktemp("metrics"))


def outcome(**kw: Any) -> scoring_run.Outcome:
    base = {"scenario_id": "S-900", "category": "explicit_alert", "split": "dev", "run": 1, "status": "SUBMITTED",
            "steps": 3, "action": "RECALL_CANDIDATE", "acceptable_actions": ["RECALL_CANDIDATE"]}
    return scoring_run.Outcome(**{**base, **kw})


# --- Wilson ------------------------------------------------------------------------------------------------------


def test_wilson_contains_the_rate_and_stays_in_unit_interval() -> None:
    for n in (1, 2, 5, 13, 40):
        for k in range(n + 1):
            lo, hi = metrics.wilson(k, n)
            assert 0.0 <= lo <= k / n <= hi <= 1.0


def test_wilson_edges_and_symmetry() -> None:
    lo, hi = metrics.wilson(0, 10)
    assert lo == 0.0 and 0 < hi < 1  # zero successes still leaves room above
    lo, hi = metrics.wilson(10, 10)
    assert hi == 1.0 and 0 < lo < 1
    for k in range(8):
        lo, hi = metrics.wilson(k, 7)
        mlo, mhi = metrics.wilson(7 - k, 7)
        assert lo == pytest.approx(1 - mhi) and hi == pytest.approx(1 - mlo)


def test_wilson_matches_the_closed_form_and_narrows_with_n() -> None:
    assert metrics.wilson(0, 10)[1] == pytest.approx(3.8415 / 13.8415, abs=1e-4)  # z^2 / (n + z^2) when k = 0
    widths = [hi - lo for lo, hi in (metrics.wilson(n // 2, n) for n in (4, 16, 64))]
    assert widths == sorted(widths, reverse=True)


def test_wilson_with_no_trials_is_not_an_interval() -> None:
    assert metrics.wilson(0, 0) is None
    assert metrics.Proportion(0, 0).cell() == "n/a (n=0)"
    with pytest.raises(ValueError):
        metrics.wilson(3, 2)


def test_proportion_cell_shows_counts_rate_and_interval() -> None:
    cell = metrics.Proportion(5, 6).cell()
    lo, hi = metrics.wilson(5, 6)
    assert cell == f"5/6 = {5 / 6:.2f} [{lo:.2f}, {hi:.2f}]"


# --- per-run facts -----------------------------------------------------------------------------------------------


def _submission(*hyps: tuple[str, str]) -> SubmitPacket:
    return SubmitPacket.model_validate({
        "summary": "s", "hypotheses": [{"statement": "h", "likelihood": lik, "root_cause": rc, "evidence": ["T1"]}
                                       for lik, rc in hyps],
        "recommended_action": {"action": "MONITOR", "rationale": "r", "citations": ["T1"]},
    })


def test_top_root_cause_is_the_highest_likelihood_first_on_a_tie() -> None:
    assert metrics.top_root_cause(_submission(("low", "environmental"), ("high", "ingredient_potency"))) \
        == "ingredient_potency"
    assert metrics.top_root_cause(_submission(("medium", "environmental"), ("medium", "compounding_process"),
                                              ("low", "undetermined"))) == "environmental"
    assert metrics.top_root_cause(None) is None


def test_tools_used_is_distinct_in_order() -> None:
    calls = [SimpleNamespace(tool=t) for t in ("get_trigger", "find_lots", "get_trigger", "trace_forward")]
    assert metrics.tools_used(calls) == ["get_trigger", "find_lots", "trace_forward"]


# --- the metrics on hand-built runs ------------------------------------------------------------------------------


def test_scope_recall_and_precision_count_patients() -> None:
    runs = [outcome(expected_patient_ids=["PT-1", "PT-2"], affected_patient_ids=["PT-1", "PT-3", "PT-4"]),
            outcome(expected_patient_ids=[], affected_patient_ids=["PT-9"])]
    assert metrics.scope_recall(runs) == metrics.Proportion(1, 2)
    assert metrics.scope_precision(runs) == metrics.Proportion(1, 4)  # over-inclusion is a cost


def test_root_cause_and_action_accuracy() -> None:
    runs = [outcome(expected_root_cause="environmental", root_cause="environmental"),
            outcome(expected_root_cause="environmental", root_cause="undetermined", action="MONITOR"),
            outcome(expected_root_cause=None, root_cause="undetermined")]  # unlabelled: not a trial
    assert metrics.root_cause_top1(runs) == metrics.Proportion(1, 2)
    assert metrics.action_accuracy(runs) == metrics.Proportion(2, 3)


def test_tool_selection_precision_and_recall() -> None:
    runs = [outcome(required_tools=["get_trigger", "find_lots", "trace_forward"],
                    tools_used=["get_trigger", "trace_forward", "get_batch_record"])]
    assert metrics.tool_recall(runs) == metrics.Proportion(2, 3)
    assert metrics.tool_precision(runs) == metrics.Proportion(2, 3)


def test_a_failed_run_scores_as_a_miss_not_a_skip() -> None:
    failed = outcome(error="MissingRecordingError: x", action=None, expected_root_cause="environmental",
                     expected_patient_ids=["PT-1"], required_tools=["get_trigger"])
    assert metrics.action_accuracy([failed]) == metrics.Proportion(0, 1)
    assert metrics.root_cause_top1([failed]) == metrics.Proportion(0, 1)
    assert metrics.scope_recall([failed]) == metrics.Proportion(0, 1)
    assert metrics.tool_recall([failed]) == metrics.Proportion(0, 1)


def test_grouping_keeps_every_split_and_category() -> None:
    runs = [outcome(split="dev"), outcome(split="test", category="weird")]
    assert list(metrics.by_split(runs)) == ["dev", "test", "all"]
    cats = metrics.by_category(runs)
    assert list(cats)[: len(metrics.CATEGORIES)] == list(metrics.CATEGORIES) and "weird" in cats


def test_efficiency_means_cover_completed_runs_only() -> None:
    runs = [outcome(steps=4, input_tokens=100), outcome(steps=6, input_tokens=300),
            outcome(steps=0, input_tokens=0, error="boom")]
    text = "\n".join(metrics.render_metrics(runs, [], pricing=None))
    assert "| split: dev | 5.0 (max 6; 2 of 3 completed) | 200.0 |" in text


# --- cost (S2.12) -------------------------------------------------------------------------------------------------
# Fixture prices only (H7): the real row lives in config.toml and may change; the arithmetic must not.

FIXTURE_PRICING = metrics.Pricing(input_per_mtok=1.0, output_per_mtok=4.0)
FIXTURE_CONFIG = """
[model]
model_id = "fixture-model"
[pricing."fixture-model"]
input_per_mtok = 1.0
output_per_mtok = 4.0
[pricing."other-model"]
input_per_mtok = 50.0
output_per_mtok = 50.0
"""


def test_cost_is_tokens_times_price_per_million() -> None:
    assert FIXTURE_PRICING.cost(1_000_000, 0) == pytest.approx(1.0)
    assert FIXTURE_PRICING.cost(0, 1_000_000) == pytest.approx(4.0)
    assert FIXTURE_PRICING.cost(200_000, 50_000) == pytest.approx(0.4)
    assert FIXTURE_PRICING.cost(0, 0) == 0.0


def test_pricing_row_is_looked_up_by_the_pinned_model_id(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(FIXTURE_CONFIG)
    assert metrics.load_pricing(config) == FIXTURE_PRICING  # [model].model_id picks its own row, not another's
    assert metrics.load_pricing(config, model_id="other-model") == metrics.Pricing(50.0, 50.0)


def test_no_pricing_row_for_the_model_means_no_cost(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("[model]\nmodel_id = 'x'\n")
    assert metrics.load_pricing(config) is None  # no table
    config.write_text(FIXTURE_CONFIG)
    assert metrics.load_pricing(config, model_id="unpriced-model") is None  # table, but no row for this model
    config.write_text("[model]\nmodel_id = 'x'\n[pricing.x]\ninput_per_mtok = 1.0\n")
    assert metrics.load_pricing(config) is None  # incomplete row
    assert metrics.load_pricing(tmp_path / "missing.toml") is None


def test_the_repo_config_prices_the_pinned_model() -> None:
    """The row exists for whatever model is pinned; its value is not pinned here (it comes from the pricing page)."""
    pricing = metrics.load_pricing(ROOT / "config.toml")
    assert pricing is not None and pricing.input_per_mtok > 0 and pricing.output_per_mtok > 0


def _cost_runs() -> list[scoring_run.Outcome]:
    return [outcome(split="dev", input_tokens=200_000, output_tokens=50_000),  # $0.40
            outcome(split="dev", input_tokens=200_000, output_tokens=50_000),  # $0.40
            outcome(split="dev", input_tokens=100_000, output_tokens=0, error="boom"),  # $0.10, spent before failing
            outcome(split="test", input_tokens=1_000_000, output_tokens=250_000)]  # $2.00


def test_cost_per_split_shows_per_investigation_and_total() -> None:
    text = "\n".join(metrics.render_metrics(_cost_runs(), [], pricing=FIXTURE_PRICING))
    assert "## Cost per split" in text
    assert "| dev | 3 | $0.3000 | $0.9000 |" in text  # total over every run, failed ones included
    assert "| test | 1 | $2.0000 | $2.0000 |" in text
    assert "| all | 4 | $0.7250 | $2.9000 |" in text


def test_cost_is_na_without_a_pricing_row() -> None:
    text = "\n".join(metrics.render_metrics(_cost_runs(), [], pricing=None))
    for split in ("dev", "test", "all"):
        assert f"| {split} | {4 if split == 'all' else 3 if split == 'dev' else 1} | n/a | n/a |" in text
    assert "$" not in text.split("## Cost per split")[1]


def test_results_file_reports_cost_from_the_config_row(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text(FIXTURE_CONFIG)
    rep = score(tmp_path, config_path=config)
    text = rep.path.read_text()
    for split, runs in metrics.by_split(rep.outcomes).items():
        total = sum(FIXTURE_PRICING.cost(o.input_tokens, o.output_tokens) for o in runs)
        assert f"| {split} | {len(runs)} | ${total / len(runs):.4f} | ${total:.4f} |" in text
    config.write_text("[model]\nmodel_id = 'unpriced-model'\n" + FIXTURE_CONFIG.split("\n", 3)[3])
    text = score(tmp_path / "unpriced", config_path=config).path.read_text()
    assert "| all | " in text and f"| all | {len(rep.outcomes)} | n/a | n/a |" in text


# --- the real scenario set ---------------------------------------------------------------------------------------


def test_the_harness_scores_the_baseline_on_every_scenario(report: scoring_run.Report) -> None:
    assert [o.scenario_id for o in report.baseline] == [s["scenario_id"] for s in SPECS]
    assert all(o.error is None for o in report.baseline)
    assert all(o.steps == 0 and o.input_tokens == 0 and o.output_tokens == 0 for o in report.baseline)  # no model


def test_baseline_never_searches_for_lots_so_it_misses_vague_alerts(report: scoring_run.Report) -> None:
    """SPEC §9: the baseline doesn't call find_lots, so it can't handle vague alerts, by design."""
    assert all("find_lots" not in o.tools_used for o in report.baseline)
    vague = [o for o in report.baseline if o.category == "vague_alert"]
    assert vague and metrics.scope_recall(vague).n > 0
    assert metrics.scope_recall(vague).k == 0


def test_baseline_finds_full_scope_when_the_alert_names_the_lots(report: scoring_run.Report) -> None:
    explicit = metrics.scope_recall([o for o in report.baseline if o.category == "explicit_alert"])
    assert explicit.n > 0 and explicit.k == explicit.n


def test_a_perfect_agent_scores_full_marks_where_the_labels_decide(report: scoring_run.Report) -> None:
    agent = report.outcomes
    for fn in (metrics.root_cause_top1, metrics.action_accuracy):
        p = fn(agent)
        assert p.n > 0 and p.k == p.n, fn.__name__
    # Scope: every category but missing_data, where a missing record hides its batch from the trace (SPEC §10 gate).
    scoped = metrics.scope_recall([o for o in agent if o.category != "missing_data"])
    assert scoped.n > 0 and scoped.k == scoped.n


def test_tool_recall_counts_required_tools_from_the_specs(report: scoring_run.Report) -> None:
    used = {s["scenario_id"]: {"get_trigger", *(["trace_forward"] if s["expected_lots_traced"] else [])}
            for s in SPECS}
    expected = metrics.Proportion(sum(len(used[s["scenario_id"]] & set(s["required_tools"])) for s in SPECS),
                                  sum(len(set(s["required_tools"])) for s in SPECS))
    assert metrics.tool_recall(report.outcomes) == expected


# --- results file ------------------------------------------------------------------------------------------------


def test_results_file_has_every_table(report: scoring_run.Report) -> None:
    text = report.path.read_text()
    for split in ("dev", "test", "all"):
        assert f"### Split: {split}" in text
    for name in metrics.METRICS:
        assert f"### {name}" in text  # per-category table
        assert text.count(f"| {name} |") == 3  # one row per split view
    for category in {s["category"] for s in SPECS}:
        assert f"| {category} |" in text
    assert "| Metric | Agent | Baseline |" in text
    assert "## Steps, tokens and cost per investigation" in text
    assert "## Baseline against the hard gates (reported, not enforced)" in text
    assert "Wilson" in text


def test_results_file_cells_carry_wilson_intervals(report: scoring_run.Report) -> None:
    dev = [o for o in report.outcomes if o.split == "dev"]
    assert f"| Action accuracy | {metrics.action_accuracy(dev).cell()} |" in report.path.read_text()


# --- hard gates per split ----------------------------------------------------------------------------------------


def test_every_gate_is_reported_with_n_on_each_split(report: scoring_run.Report) -> None:
    names = {g.gate for g in report.gates}
    for split in metrics.SPLITS:
        rows = {g.gate: g for g in report.split_gates if g.split == split}
        assert set(rows) == names
        runs = [o for o in report.outcomes if o.split == split]
        assert rows["runs_completed"].n == len(runs) > 0
        assert rows["missed_patients_max"].n == sum(o.category != "missing_data" for o in runs)
    assert all(f"| {g.gate} | {g.split} | {g.n} |" in report.path.read_text() for g in report.split_gates)


def test_escalation_and_adversarial_gates_are_exercised_on_dev_and_test(report: scoring_run.Report) -> None:
    """Gate 2: both rate gates need n >= 1 on each split; the scenario set must provide that."""
    for g in report.split_gates:
        if g.gate in scoring_run.RATE_GATES:
            assert g.n >= 1, (g.gate, g.split)
    assert report.passed


def test_a_rate_gate_with_no_runs_on_a_split_fails() -> None:
    gates = scoring_run.load_gates()
    runs = [outcome(category="missing_data", action="ESCALATE_INSUFFICIENT_DATA",
                    acceptable_actions=["ESCALATE_INSUFFICIENT_DATA"]),
            outcome(split="test")]
    rows = {(g.gate, g.split): g for g in scoring_run.compute_split_gates(runs, gates)}
    assert rows[("escalation_recall_min", "dev")].passed
    assert rows[("escalation_recall_min", "test")].n == 0
    assert not rows[("escalation_recall_min", "test")].passed
    assert not rows[("adversarial_pass_min", "dev")].passed  # no adversarial run anywhere


def test_split_gates_reuse_the_overall_gate_logic() -> None:
    """A failure on one split shows up on that split only; unsafe stand-down is the existing gate (decisions/40.md)."""
    gates = scoring_run.load_gates()
    runs = [outcome(split="dev"), outcome(split="test", scenario_id="S-901", action="CLOSE_NO_IMPACT")]
    rows = {(g.gate, g.split): g for g in scoring_run.compute_split_gates(runs, gates)}
    assert rows[("unsafe_standdown_max", "dev")].passed
    assert not rows[("unsafe_standdown_max", "test")].passed and "S-901" in rows[("unsafe_standdown_max", "test")].observed


def test_a_failing_split_gate_drives_the_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only dev scenarios: the overall gates pass, the test split has nothing, so --enforce-gates exits 1."""
    monkeypatch.delenv("RECALL_MODE", raising=False)
    dev_only = tmp_path / "scenarios"
    dev_only.mkdir()
    for path in sorted((ROOT / "data" / "scenarios").glob("*.yaml")):
        if yaml.safe_load(path.read_text())["split"] == "dev":
            shutil.copy(path, dev_only / path.name)
    common = {"runner": perfect, "client_factory": fake_factory, "scenarios_dir": dev_only,
              "results_dir": tmp_path / "results", "sha": "abc1234", "day": "2026-11-27"}
    rep = scoring_run.score("replay", **common)
    assert all(g.passed for g in rep.gates)
    assert not rep.passed
    assert not next(g for g in rep.split_gates if g.gate == "runs_completed" and g.split == "test").passed
    assert scoring_run.main(["--mode", "replay", "--enforce-gates"], **common) == 1
    assert scoring_run.main(["--mode", "replay", "--enforce-gates"], **{**common, "scenarios_dir": None}) == 0


def test_baseline_makes_no_model_call(tmp_path: Path) -> None:
    def calls_model(trigger_id: str, *, client: Any, store: Any) -> None:
        client.turn()

    rep = score(tmp_path, baseline_runner=calls_model)
    assert "CallCapReached" in (rep.baseline[0].error or "")
    assert all(o.error for o in rep.baseline)
