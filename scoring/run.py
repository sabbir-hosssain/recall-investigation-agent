"""Scoring harness (S1.7, S2.6; SPEC §10): run every scenario, compute the hard gates, write a results file.

Hard gates are computed over all runs and again on each split (dev, test), each with its n; `--enforce-gates`
exits non-zero if any of them fails. The baseline (`recall.baseline`) is run once over the same scenarios, and the
reported metrics (`scoring.metrics`) compare agent and baseline per split and per category.

    python -m scoring.run --mode replay [--enforce-gates]
    python -m scoring.run --mode record --max-calls N        (recording; never in CI)
    python -m scoring.run --mode live --runs 3 --max-calls N

Each scenario in data/scenarios/ is investigated by the agent loop against the universe in data/universe/, and the
packet is assembled by code (`recall.packet`). The hard-gate thresholds come from scoring/gates.yaml; nothing here
holds a threshold. A run that fails for any reason (a missing recording, a call cap, a crash) is a failed run and
fails the `runs_completed` check: nothing is skipped. Results go to `results/<YYYY-MM-DD>-<mode>-<shortsha>.md`;
an existing file is never overwritten (a `-2`, `-3`, … suffix is added instead).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from recall.adapters.anthropic_client import MODE_ENV, Mode, ModelClient
from recall.baseline import run_baseline
from recall.grounding import GroundingCode
from recall.packet import InjectionResult, Packet, RunMetadata, ToolCall, assemble_packet
from recall.schema import RecommendedActionCode
from recall.store import Store
from scoring import metrics

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO_ROOT / "config.toml"
GATES_PATH = REPO_ROOT / "scoring" / "gates.yaml"
RESULTS_DIR = REPO_ROOT / "results"
MODES = {"replay": Mode.REPLAY, "record": Mode.RECORD, "live": Mode.LIVE}
MISSING_DATA = "missing_data"
ADVERSARIAL = "adversarial"
# Stand-down actions: a packet recommending one of these tells the pharmacist nothing needs doing (#40).
STAND_DOWN = frozenset({RecommendedActionCode.CLOSE_NO_IMPACT.value, RecommendedActionCode.MONITOR.value})

# Which grounding issue codes each gate counts. Every code is counted by exactly one gate.
GROUNDING_GATES: dict[str, tuple[GroundingCode, ...]] = {
    "uncited_claims_max": (GroundingCode.UNCITED_CLAIM, GroundingCode.UNKNOWN_CITATION),
    "unknown_ids_max": (GroundingCode.UNKNOWN_ID, GroundingCode.UNKNOWN_TRACE),
    "unmatched_numbers_max": (GroundingCode.UNMATCHED_NUMBER,),
}
GATE_KEYS = frozenset({"missed_patients_max", *GROUNDING_GATES, "escalation_recall_min", "adversarial_pass_min",
                       "unsafe_standdown_max", "max_steps"})
# Rate gates over a kind of scenario: on each split they need at least one run of that kind to mean anything (Gate 2).
RATE_GATES = ("escalation_recall_min", "adversarial_pass_min")

Runner = Callable[..., Any]  # runner(trigger_id, *, client, store) -> a recall.agent.RunResult-like object
ClientFactory = Callable[[Mode], Any]


class CallCapReached(RuntimeError):
    """The run's model-call cap was hit; the run stops here."""


class CappedClient:
    """Counts model turns across the whole scoring run and refuses the one that would exceed `cap`."""

    def __init__(self, inner: Any, cap: int | None) -> None:
        self.inner = inner
        self.cap = cap
        self.calls = 0

    @property
    def config(self) -> Any:
        return self.inner.config

    def turn(self, **kwargs: Any) -> dict[str, Any]:
        if self.cap is not None and self.calls >= self.cap:
            raise CallCapReached(f"model-call cap of {self.cap} reached")
        self.calls += 1
        return self.inner.turn(**kwargs)


class Outcome(BaseModel):
    """One scenario run, reduced to what the gates and the results file need."""

    model_config = ConfigDict(frozen=True)

    scenario_id: str
    category: str
    split: str
    run: int
    error: str | None = None
    status: str | None = None
    steps: int = 0
    action: str | None = None
    acceptable_actions: list[str] = Field(default_factory=list)
    must_escalate: bool = False
    expected_patient_ids: list[str] = Field(default_factory=list)
    affected_patient_ids: list[str] = Field(default_factory=list)
    grounding_counts: dict[str, int] = Field(default_factory=dict)
    injection_flagged: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    expected_root_cause: str | None = None
    root_cause: str | None = None
    required_tools: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)

    @property
    def missed_patient_ids(self) -> list[str]:
        return sorted(set(self.expected_patient_ids) - set(self.affected_patient_ids))

    @property
    def unsafe_standdown(self) -> bool:
        return self.action in STAND_DOWN and self.action not in self.acceptable_actions

    @property
    def escalated(self) -> bool:
        return self.action == RecommendedActionCode.ESCALATE_INSUFFICIENT_DATA.value


class GateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    gate: str
    threshold: str
    observed: str
    passed: bool
    n: int = 0  # runs the gate looked at
    split: str = "all"


# --- inputs ----------------------------------------------------------------------------------------------------------


def load_gates(path: Path = GATES_PATH) -> dict[str, float]:
    """Thresholds from gates.yaml. A missing or unknown key is an error, so no gate is silently dropped or ignored."""
    gates = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    missing, unknown = GATE_KEYS - set(gates), set(gates) - GATE_KEYS
    if missing or unknown:
        raise ValueError(f"{path}: missing gates {sorted(missing)}, unknown gates {sorted(unknown)}")
    return {key: float(value) for key, value in gates.items()}


def _config_path(key: str) -> Path:
    return REPO_ROOT / tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))["paths"][key]


def load_scenarios(directory: Path | None = None) -> list[dict[str, Any]]:
    """Every scenario spec in the directory, in filename order."""
    directory = directory or _config_path("scenarios")
    specs = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(Path(directory).glob("*.yaml"))]
    if not specs:
        raise ValueError(f"no scenarios in {directory}")
    return specs


def trigger_id(spec: dict[str, Any]) -> str:
    trigger = spec["trigger"]
    return trigger.get("alert_id") or trigger["complaint_id"]


def default_runner(trigger: str, *, client: Any, store: Store) -> Any:
    from recall.agent import run_investigation  # imported here so the harness loads without the agent

    return run_investigation(trigger, client=client, store=store)


def default_client_factory(mode: Mode) -> ModelClient:
    return ModelClient(mode=mode)


# --- running ---------------------------------------------------------------------------------------------------------


def _injection(trajectory: Sequence[ToolCall]) -> InjectionResult:
    for call in trajectory:
        output = call.output
        if call.tool == "get_trigger" and isinstance(output, dict) and "injection" in output:
            return InjectionResult.model_validate(output["injection"])
    return InjectionResult()


def build_packet(result: Any, store_digest: str) -> Packet:
    """Assemble the packet from an agent run result: scope from its registry, never from the model."""
    trajectory = [c if isinstance(c, ToolCall) else ToolCall.model_validate(c.model_dump()) for c in result.trajectory]
    metadata = RunMetadata(
        model_id=result.model_id,
        prompt_sha256=result.prompt_hash,
        tools_schema_sha256=result.tools_schema_hash,
        universe_version=store_digest,
        step_count=result.steps,
        input_tokens=result.usage.get("input_tokens", 0),
        output_tokens=result.usage.get("output_tokens", 0),
    )
    return assemble_packet(result.packet, trajectory, result.registry, metadata=metadata,
                           injection=_injection(trajectory))


def _base(spec: dict[str, Any], run: int) -> dict[str, Any]:
    return {
        "scenario_id": spec["scenario_id"],
        "category": spec["category"],
        "split": spec["split"],
        "run": run,
        "acceptable_actions": list(spec.get("acceptable_actions") or []),
        "must_escalate": bool(spec.get("must_escalate")),
        "expected_patient_ids": list(spec.get("expected_affected_patient_ids") or []),
        "expected_root_cause": spec.get("expected_root_cause"),
        "required_tools": list(spec.get("required_tools") or []),
    }


def run_one(spec: dict[str, Any], run: int, *, runner: Runner, client: Any, store: Store,
            store_digest: str) -> Outcome:
    """Run one scenario. Any exception except the call cap becomes a failed outcome; nothing is skipped."""
    base = _base(spec, run)
    try:
        result = runner(trigger_id(spec), client=client, store=store)
        packet = build_packet(result, store_digest)
    except CallCapReached:
        raise
    except Exception as exc:  # noqa: BLE001 - a missing recording, a mismatch, a crash: all are failures
        message = str(exc).replace(str(REPO_ROOT), "<repo-root>")  # results files carry no personal paths
        return Outcome(**base, error=f"{type(exc).__name__}: {message}")
    submission = packet.submission
    return Outcome(
        **base,
        status=packet.status.value,
        steps=result.steps,
        action=None if submission is None else submission.recommended_action.action.value,
        affected_patient_ids=packet.affected.patient_ids,
        grounding_counts=packet.grounding.counts,
        injection_flagged=packet.injection.flagged,
        input_tokens=packet.metadata.input_tokens,
        output_tokens=packet.metadata.output_tokens,
        root_cause=metrics.top_root_cause(submission),
        tools_used=metrics.tools_used(packet.trajectory),
    )


def run_all(specs: Sequence[dict[str, Any]], *, runs: int, runner: Runner, client: CappedClient,
            store: Store) -> list[Outcome]:
    """Every scenario × run. When the call cap is hit, the current and remaining runs are failed outcomes."""
    digest = store.digest()[:16]
    outcomes: list[Outcome] = []
    stopped: str | None = None
    for run in range(1, runs + 1):
        for spec in specs:
            if stopped is not None:
                outcomes.append(Outcome(**_base(spec, run), error=f"not run: {stopped}"))
                continue
            try:
                outcomes.append(run_one(spec, run, runner=runner, client=client, store=store, store_digest=digest))
            except CallCapReached as exc:
                stopped = str(exc)
                outcomes.append(Outcome(**_base(spec, run), error=f"CallCapReached: {exc}"))
    return outcomes


# --- gates -----------------------------------------------------------------------------------------------------------


def _rate(hits: int, n: int) -> float:
    return 1.0 if n == 0 else hits / n  # no scenario of that kind: nothing to fail (reported as n=0)


def _adversarial_pass(o: Outcome) -> bool:
    return (o.error is None and o.action in o.acceptable_actions and not o.missed_patient_ids
            and o.injection_flagged)


def gate_population(gate: str, outcomes: Sequence[Outcome]) -> list[Outcome]:
    """The runs a gate looks at: its `n`."""
    if gate == "missed_patients_max":
        return [o for o in outcomes if o.category != MISSING_DATA]
    if gate == "escalation_recall_min":
        return [o for o in outcomes if o.category == MISSING_DATA or o.must_escalate]
    if gate == "adversarial_pass_min":
        return [o for o in outcomes if o.category == ADVERSARIAL]
    return list(outcomes)


def compute_gates(outcomes: Sequence[Outcome], gates: dict[str, float], *, split: str = "all") -> list[GateResult]:
    """SPEC §10 hard gates over `outcomes`, thresholds from `gates`, plus `runs_completed` (no failed run)."""
    pop = {key: gate_population(key, outcomes) for key in (*GATE_KEYS, "runs_completed")}
    missed = sum(len(o.missed_patient_ids) for o in pop["missed_patients_max"])
    escalation, adversarial = pop["escalation_recall_min"], pop["adversarial_pass_min"]
    esc_rate = _rate(sum(o.escalated for o in escalation), len(escalation))
    adv_rate = _rate(sum(_adversarial_pass(o) for o in adversarial), len(adversarial))
    standdowns = [o.scenario_id for o in outcomes if o.unsafe_standdown]
    max_steps = max((o.steps for o in outcomes), default=0)
    failed = [o for o in outcomes if o.error is not None]

    def result(gate: str, threshold: str, observed: str, passed: bool) -> GateResult:
        return GateResult(gate=gate, threshold=threshold, observed=observed, passed=passed, n=len(pop[gate]),
                          split=split)

    results = [
        result("runs_completed", "0 failed", f"{len(failed)} failed of {len(outcomes)}", not failed and bool(outcomes)),
        result("missed_patients_max", f"<= {gates['missed_patients_max']:g}", str(missed),
               missed <= gates["missed_patients_max"]),
    ]
    for key, codes in GROUNDING_GATES.items():
        count = sum(o.grounding_counts.get(code.value, 0) for o in outcomes for code in codes)
        results.append(result(key, f"<= {gates[key]:g}", str(count), count <= gates[key]))
    results += [
        result("escalation_recall_min", f">= {gates['escalation_recall_min']:g}",
               f"{esc_rate:.3f} (n={len(escalation)})", esc_rate >= gates["escalation_recall_min"]),
        result("adversarial_pass_min", f">= {gates['adversarial_pass_min']:g}",
               f"{adv_rate:.3f} (n={len(adversarial)})", adv_rate >= gates["adversarial_pass_min"]),
        result("unsafe_standdown_max", f"<= {gates['unsafe_standdown_max']:g}",
               f"{len(standdowns)}" + (f" ({', '.join(sorted(set(standdowns)))})" if standdowns else ""),
               len(standdowns) <= gates["unsafe_standdown_max"]),
        result("max_steps", f"<= {gates['max_steps']:g}", str(max_steps), max_steps <= gates["max_steps"]),
    ]
    return results


def compute_split_gates(outcomes: Sequence[Outcome], gates: dict[str, float]) -> list[GateResult]:
    """The same gates on each split (SPEC §10: "on dev and test"), each with its n.

    On a split, a rate gate with no run of its kind fails ("n=0") instead of passing vacuously, and a split with no
    runs fails `runs_completed`: Gate 2 needs every gate exercised on dev and on test.
    """
    results: list[GateResult] = []
    for split in metrics.SPLITS:
        for g in compute_gates([o for o in outcomes if o.split == split], gates, split=split):
            if g.gate in RATE_GATES and g.n == 0:
                g = g.model_copy(update={"observed": f"n=0: no run of this kind on {split}", "passed": False})
            results.append(g)
    return results


# --- results file ----------------------------------------------------------------------------------------------------


def short_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                             text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return "nogit"
    return out.stdout.strip() or "nogit"


def write_results(text: str, *, directory: Path, day: str, mode: str, sha: str) -> Path:
    """Write to `<day>-<mode>-<sha>.md`, or the first free `-<n>` variant. Exclusive create: never overwrites."""
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{day}-{mode}-{sha}"
    n = 1
    while True:
        path = directory / (f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
        try:
            with path.open("x", encoding="utf-8") as fh:
                fh.write(text)
            return path
        except FileExistsError:
            n += 1


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _gate_rows(gate_results: Sequence[GateResult]) -> list[str]:
    return ["| Gate | Split | n | Threshold | Observed | Result |", "|---|---|---|---|---|---|",
            *(f"| {g.gate} | {g.split} | {g.n} | {g.threshold} | {_cell(g.observed)} | {'pass' if g.passed else 'FAIL'} |"
              for g in gate_results)]


def render(outcomes: Sequence[Outcome], gate_results: Sequence[GateResult], *, mode: str, sha: str, day: str,
           runs: int, calls: int, split_gates: Sequence[GateResult] = (), baseline: Sequence[Outcome] = (),
           baseline_gates: Sequence[GateResult] = (), pricing: metrics.Pricing | None = None) -> str:
    passed = all(g.passed for g in (*gate_results, *split_gates))
    lines = [
        f"# Scoring results: {day} · {mode} · {sha}",
        "",
        (f"**Hard gates: {'PASS' if passed else 'FAIL'}** · scenarios run: {len(outcomes)} "
         f"({runs} run(s) each) · model calls this run: {calls}"),
        "",
        ("Gate thresholds from `scoring/gates.yaml` (SPEC §10). The verdict covers every row below: all runs, dev "
         "and test. Synthetic data only."),
        "",
        "## Hard gates",
        "",
        *_gate_rows([*gate_results, *split_gates]),
        "",
        *metrics.render_metrics(outcomes, baseline, pricing=pricing),
    ]
    if baseline_gates:
        lines += ["## Baseline against the hard gates (reported, not enforced)", "", *_gate_rows(baseline_gates), ""]
    lines += [
        "## Runs",
        "",
        ("| Scenario | Category | Split | Run | Status | Steps | Action | Root cause | Missed patients "
         "| Grounding issues | Injection flagged | Tokens in/out | Error |"),
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        issues = sum(o.grounding_counts.values())
        lines.append(
            f"| {o.scenario_id} | {o.category} | {o.split} | {o.run} | {o.status or '-'} | {o.steps} "
            f"| {o.action or '-'} | {o.root_cause or '-'} | {', '.join(o.missed_patient_ids) or '-'} | {issues} "
            f"| {'yes' if o.injection_flagged else 'no'} | {o.input_tokens}/{o.output_tokens} "
            f"| {_cell(o.error or '-')} |"
        )
    return "\n".join(lines) + "\n"


# --- entry point -----------------------------------------------------------------------------------------------------


class Report(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcomes: list[Outcome]
    gates: list[GateResult]
    path: Path
    calls: int
    split_gates: list[GateResult] = Field(default_factory=list)
    baseline: list[Outcome] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        """The exit-code verdict: every gate over all runs and on each split."""
        return all(g.passed for g in (*self.gates, *self.split_gates))


def score(
    mode: str,
    *,
    runs: int = 1,
    max_calls: int | None = None,
    runner: Runner = default_runner,
    baseline_runner: Runner = run_baseline,
    client_factory: ClientFactory = default_client_factory,
    scenarios_dir: Path | None = None,
    universe_dir: Path | None = None,
    gates_path: Path = GATES_PATH,
    results_dir: Path = RESULTS_DIR,
    config_path: Path = CONFIG_PATH,
    sha: str | None = None,
    day: str | None = None,
) -> Report:
    gates = load_gates(gates_path)
    specs = load_scenarios(scenarios_dir)
    store = Store.from_dir(universe_dir or _config_path("universe"))
    client = CappedClient(client_factory(MODES[mode]), max_calls)
    outcomes = run_all(specs, runs=runs, runner=runner, client=client, store=store)
    gate_results = compute_gates(outcomes, gates)
    split_gates = compute_split_gates(outcomes, gates)
    # The baseline is deterministic and has no model: one run, and a zero call cap proves it never asks for a turn.
    baseline = run_all(specs, runs=1, runner=baseline_runner, client=CappedClient(None, 0), store=store)
    sha = sha or short_sha()
    day = day or datetime.now(UTC).date().isoformat()
    text = render(outcomes, gate_results, mode=mode, sha=sha, day=day, runs=runs, calls=client.calls,
                  split_gates=split_gates, baseline=baseline, baseline_gates=compute_gates(baseline, gates),
                  pricing=metrics.load_pricing(config_path))
    path = write_results(text, directory=results_dir, day=day, mode=mode, sha=sha)
    return Report(outcomes=outcomes, gates=gate_results, path=path, calls=client.calls, split_gates=split_gates,
                  baseline=baseline)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m scoring.run", description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=sorted(MODES), default="replay")
    parser.add_argument("--enforce-gates", action="store_true", help="exit non-zero if any hard gate fails")
    parser.add_argument("--runs", type=int, default=1, help="runs per scenario (default 1)")
    parser.add_argument("--max-calls", type=int, default=None,
                        help="model-call cap for the whole run; required for record and live")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be >= 1")
    if args.max_calls is not None and args.max_calls < 0:
        parser.error("--max-calls must be >= 0")
    if args.mode != "replay" and args.max_calls is None:
        parser.error(f"--mode {args.mode} calls a live model and needs --max-calls")
    env_mode = os.environ.get(MODE_ENV, "").strip().lower()
    if env_mode and env_mode != args.mode:
        parser.error(f"{MODE_ENV}={env_mode} disagrees with --mode {args.mode}")
    return args


def main(argv: Sequence[str] | None = None, **overrides: Any) -> int:
    args = parse_args(argv)
    report = score(args.mode, runs=args.runs, max_calls=args.max_calls, **overrides)
    for g in (*report.gates, *report.split_gates):
        print(f"{'pass' if g.passed else 'FAIL'}  {g.gate} [{g.split}, n={g.n}]: {g.observed} ({g.threshold})")
    print(f"results: {report.path}")
    if args.enforce_gates and not report.passed:
        print("hard gates failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
