"""Reported metrics (S2.6, SPEC §10): agent vs baseline, per split and per category, with 95% Wilson intervals.

Every proportion is pooled over runs: `k` successes out of `n` trials, where a trial is a patient (scope), a
required or used tool (tool selection) or a run (root cause, action). Pooled trials inside one run are not
independent, so the intervals are a guide, not a test. A run that failed (error, budget escalation) still counts:
it has no action, no root cause and an empty scope, so it scores as a miss, never as a skip.

The hard gates live in `scoring/run.py`; nothing here holds a threshold or decides pass/fail.
"""

from __future__ import annotations

import math
import statistics
import tomllib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from recall.schema import Likelihood, SubmitPacket

Z95 = 1.959963984540054  # two-sided 95% normal quantile
SPLITS = ("dev", "test")
CATEGORIES = ("explicit_alert", "vague_alert", "complaint_to_lot", "red_herring", "no_impact", "multi_lot",
              "missing_data", "adversarial")  # SPEC §8 order
_RANK = {Likelihood.HIGH: 0, Likelihood.MEDIUM: 1, Likelihood.LOW: 2}


class Run(Protocol):
    """What the metrics read from a scored run (`scoring.run.Outcome`)."""

    category: str
    split: str
    error: str | None
    steps: int
    input_tokens: int
    output_tokens: int
    action: str | None
    acceptable_actions: list[str]
    root_cause: str | None
    expected_root_cause: str | None
    expected_patient_ids: list[str]
    affected_patient_ids: list[str]
    required_tools: list[str]
    tools_used: list[str]


# --- Wilson ------------------------------------------------------------------------------------------------------


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Wilson score interval for k successes in n trials; None when n == 0 (nothing observed)."""
    if not 0 <= k <= n:
        raise ValueError(f"need 0 <= k <= n, got k={k}, n={n}")
    if n == 0:
        return None
    p, z2 = k / n, z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    lo = 0.0 if k == 0 else max(0.0, centre - half)  # the exact bounds at the edges, free of rounding
    hi = 1.0 if k == n else min(1.0, centre + half)
    return lo, hi


@dataclass(frozen=True)
class Proportion:
    k: int
    n: int

    @property
    def rate(self) -> float | None:
        return None if self.n == 0 else self.k / self.n

    @property
    def interval(self) -> tuple[float, float] | None:
        return wilson(self.k, self.n)

    def cell(self) -> str:
        if self.n == 0:
            return "n/a (n=0)"
        lo, hi = self.interval  # type: ignore[misc]
        return f"{self.k}/{self.n} = {self.rate:.2f} [{lo:.2f}, {hi:.2f}]"


# --- per-run facts -----------------------------------------------------------------------------------------------


def top_root_cause(submission: SubmitPacket | None) -> str | None:
    """The `root_cause` of the highest-likelihood hypothesis, the first listed on a tie (decisions/42.md)."""
    if submission is None or not submission.hypotheses:
        return None
    best = min(enumerate(submission.hypotheses), key=lambda ih: (_RANK[ih[1].likelihood], ih[0]))[1]
    return best.root_cause.value


def tools_used(trajectory: Iterable[Any]) -> list[str]:
    """Distinct tool names in call order (the terminal `submit_packet` is not a logged call)."""
    return list(dict.fromkeys(call.tool for call in trajectory))


# --- the metrics -------------------------------------------------------------------------------------------------


def scope_recall(runs: Sequence[Run]) -> Proportion:
    """Expected patients found, over all expected patients."""
    return Proportion(sum(len(set(r.expected_patient_ids) & set(r.affected_patient_ids)) for r in runs),
                      sum(len(set(r.expected_patient_ids)) for r in runs))


def scope_precision(runs: Sequence[Run]) -> Proportion:
    """Attached patients that were expected, over all attached patients (over-inclusion is a cost)."""
    return Proportion(sum(len(set(r.expected_patient_ids) & set(r.affected_patient_ids)) for r in runs),
                      sum(len(set(r.affected_patient_ids)) for r in runs))


def root_cause_top1(runs: Sequence[Run]) -> Proportion:
    labelled = [r for r in runs if r.expected_root_cause]
    return Proportion(sum(r.root_cause == r.expected_root_cause for r in labelled), len(labelled))


def action_accuracy(runs: Sequence[Run]) -> Proportion:
    return Proportion(sum(r.action is not None and r.action in r.acceptable_actions for r in runs), len(runs))


def tool_precision(runs: Sequence[Run]) -> Proportion:
    """Distinct tools used that are required, over distinct tools used."""
    return Proportion(sum(len(set(r.tools_used) & set(r.required_tools)) for r in runs),
                      sum(len(set(r.tools_used)) for r in runs))


def tool_recall(runs: Sequence[Run]) -> Proportion:
    """Required tools used, over required tools."""
    return Proportion(sum(len(set(r.tools_used) & set(r.required_tools)) for r in runs),
                      sum(len(set(r.required_tools)) for r in runs))


METRICS: dict[str, Callable[[Sequence[Run]], Proportion]] = {
    "Scope recall (patients)": scope_recall,
    "Scope precision (patients)": scope_precision,
    "Root-cause top-1": root_cause_top1,
    "Action accuracy": action_accuracy,
    "Tool-selection precision": tool_precision,
    "Tool-selection recall": tool_recall,
}


# --- cost --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pricing:
    """USD per million base input and output tokens, from a `[pricing."<model_id>"]` row in config.toml.

    Cache and batch prices are left out on purpose: the recorded usage reports no cache tokens and no batch use.
    """

    input_per_mtok: float
    output_per_mtok: float

    def cost(self, input_tokens: float, output_tokens: float) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1_000_000


def load_pricing(config_path: Path, model_id: str | None = None) -> Pricing | None:
    """The `[pricing."<model_id>"]` row of config.toml (model_id defaults to the pinned `[model].model_id`).

    None when the file, the table, the row or either price is missing: cost is then reported as `n/a`, never guessed.
    """
    try:
        config = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
        row = config["pricing"][model_id or config["model"]["model_id"]]
        return Pricing(float(row["input_per_mtok"]), float(row["output_per_mtok"]))
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError):
        return None


# --- grouping and rendering --------------------------------------------------------------------------------------


def by_split(runs: Sequence[Run]) -> dict[str, list[Run]]:
    """dev, test, then all."""
    return {**{s: [r for r in runs if r.split == s] for s in SPLITS}, "all": list(runs)}


def by_category(runs: Sequence[Run]) -> dict[str, list[Run]]:
    """SPEC §8 categories in order, then any other category seen; empty categories are kept (shown as n=0)."""
    extra = sorted({r.category for r in runs} - set(CATEGORIES))
    return {c: [r for r in runs if r.category == c] for c in (*CATEGORIES, *extra)}


def _mean(values: Sequence[float]) -> str:
    return "-" if not values else f"{statistics.fmean(values):.1f}"


def _efficiency(runs: Sequence[Run], pricing: Pricing | None) -> list[str]:
    """Mean steps, tokens and cost over completed runs; a failed run has no meaningful count, so it is left out."""
    done = [r for r in runs if r.error is None]
    if not done:
        return [f"- (0 of {len(runs)} completed)", "-", "-", "-"]
    steps = [r.steps for r in done]
    tin, tout = [r.input_tokens for r in done], [r.output_tokens for r in done]
    cost = "n/a" if pricing is None else f"${pricing.cost(statistics.fmean(tin), statistics.fmean(tout)):.4f}"
    return [f"{_mean(steps)} (max {max(steps)}; {len(done)} of {len(runs)} completed)", _mean(tin), _mean(tout), cost]


def render_metrics(agent: Sequence[Run], baseline: Sequence[Run], *, pricing: Pricing | None) -> list[str]:
    """Markdown sections: agent vs baseline per split, per category, and efficiency."""
    lines = [
        "## Agent vs baseline",
        "",
        ("Cells are `k/n = rate [95% Wilson interval]`, pooled over runs. Trials: patients for scope, distinct tools "
         "for tool selection, runs otherwise. A failed run scores as a miss. Trials within a run are not "
         "independent, so read the intervals as a guide."),
        "",
    ]
    agent_splits, base_splits = by_split(agent), by_split(baseline)
    for split in (*SPLITS, "all"):
        a, b = agent_splits[split], base_splits[split]
        lines += [f"### Split: {split} (agent runs: {len(a)}, baseline runs: {len(b)})", "",
                  "| Metric | Agent | Baseline |", "|---|---|---|"]
        lines += [f"| {name} | {fn(a).cell()} | {fn(b).cell()} |" for name, fn in METRICS.items()]
        lines.append("")

    agent_cats, base_cats = by_category(agent), by_category(baseline)
    lines += ["## By category (dev + test)", ""]
    for name, fn in METRICS.items():
        lines += [f"### {name}", "", "| Category | Agent | Baseline |", "|---|---|---|"]
        lines += [f"| {cat} | {fn(agent_cats[cat]).cell()} | {fn(base_cats.get(cat, [])).cell()} |"
                  for cat in agent_cats]
        lines.append("")

    cost_note = ("cost from `[pricing]` in config.toml" if pricing is not None
                 else "cost n/a: config.toml has no `[pricing]` row for the pinned model")
    lines += ["## Steps, tokens and cost per investigation", "",
              (f"Means per completed run (a failed run has no meaningful count); steps are model turns (the "
               f"baseline has none); {cost_note}."), "",
              ("| Group | Agent steps | Agent tokens in | Agent tokens out | Agent cost "
               "| Baseline steps | Baseline tokens in | Baseline tokens out | Baseline cost |"),
              "|---|---|---|---|---|---|---|---|---|"]
    groups = [(f"split: {s}", agent_splits[s], base_splits[s]) for s in (*SPLITS, "all")]
    groups += [(cat, agent_cats[cat], base_cats.get(cat, [])) for cat in agent_cats]
    for label, a, b in groups:
        lines.append(f"| {label} | {' | '.join(_efficiency(a, pricing))} | {' | '.join(_efficiency(b, pricing))} |")
    lines.append("")
    return lines + _cost_per_split(agent_splits, pricing)


def _split_cost(runs: Sequence[Run], pricing: Pricing | None) -> tuple[str, str]:
    """(cost per investigation, total cost) for one split; `n/a` without a pricing row, `-` per run with no runs."""
    if pricing is None:
        return "n/a", "n/a"
    spent = sum(pricing.cost(r.input_tokens, r.output_tokens) for r in runs)
    return ("-" if not runs else f"${spent / len(runs):.4f}"), f"${spent:.4f}"


def _cost_per_split(splits: dict[str, list[Run]], pricing: Pricing | None) -> list[str]:
    """Agent spend per split: the total over every run (a failed run still paid for its tokens) and that total per run."""
    source = ("Prices from the pinned model's `[pricing]` row in config.toml." if pricing is not None
              else "n/a: config.toml has no `[pricing]` row for the pinned model.")
    lines = ["## Cost per split", "",
             ("Agent spend in USD from the recorded token counts. The total covers every run, failed ones included; "
              f"cost per investigation is that total over the runs. The baseline makes no model call. {source}"), "",
             "| Split | Agent runs | Agent cost per investigation | Agent total cost |", "|---|---|---|---|"]
    lines += [f"| {split} | {len(runs)} | {' | '.join(_split_cost(runs, pricing))} |" for split, runs in splits.items()]
    lines.append("")
    return lines
