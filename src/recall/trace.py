"""Replay traces for the static viewer (SPEC §12): `recall trace` → viewer/traces/*.json.

Four showcase scenarios (vague alert, complaint to lot, red herring, injection) are investigated in REPLAY from the
committed recordings; the packet is assembled by code exactly as in scoring (scope from the run's trace registry),
and patient names are joined by `recall.names` at export, for display only. Timing is pinned to zero so the output
is byte-for-byte reproducible: tests/test_trace_drift.py regenerates every file and fails on any difference.

This module writes only the JSON files under the output directory. It never writes a decision or an audit record:
the viewer's decision buttons are simulated in the browser and save nothing.

`render_overview` builds viewer/overview.json for the "How it works" page (S4.5). Every number that page shows comes
from it: the S-008 fan-out and grounding result (from the rendered showcase trace; patient IDs only, never names),
the test-split agent-vs-baseline metrics (the test scenarios replayed and scored by `scoring.run` and
`scoring.metrics`), the LIVE variance rates, the Gate 2 label corrections and the missing-data finding (from the
committed files the README cites), and the harness numbers (from docs/HARNESS.md's comparison table, this repo's
side). tests/test_overview.py regenerates it and fails on any difference.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from recall import tools
from recall.adapters.anthropic_client import Mode, ModelClient
from recall.agent import RunResult, run_investigation
from recall.baseline import run_baseline
from recall.names import patient_names
from recall.packet import InjectionResult, Packet, RunMetadata, ToolCall, assemble_packet
from recall.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config.toml"
DEFAULT_OUT = REPO_ROOT / "viewer" / "traces"
TRACE_VERSION = "1"
INDEX = "index.json"
# One dev-split scenario per showcase story (SPEC §12), in the order the viewer lists them; the same four as the
# demo fixtures in data/demo/ (S3.5).
SHOWCASE: tuple[str, ...] = ("S-008", "S-002", "S-017", "S-029")
# The "How it works" page (S4.5): its data file sits next to the replay viewer, and its fan-out story is the
# vague-alert showcase trace.
OVERVIEW = "overview.json"
DEFAULT_OVERVIEW = REPO_ROOT / "viewer" / OVERVIEW
OVERVIEW_VERSION = "1"
FANOUT_SCENARIO = SHOWCASE[0]
README_PATH = REPO_ROOT / "README.md"
GATE2_PATH = REPO_ROOT / "decisions" / "gate-2.md"
HARNESS_PATH = REPO_ROOT / "docs" / "HARNESS.md"
HARNESS_DESIGN_PATH = REPO_ROOT / "docs" / "HARNESS_DESIGN.md"
DECISIONS_DIR = REPO_ROOT / "decisions"
HARNESS_TABLE = "## Compared with compound-intake-demo"
HARNESS_COLUMNS = ("Issues closed", "Blocking reviewer catches", "Escalations", "Hard-gate fails on main", "Wall-clock",
                   "Live calls", "Architect min", "Spend")

Runner = Callable[..., RunResult]


def _config_path(key: str) -> Path:
    return REPO_ROOT / tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))["paths"][key]


def load_showcase(scenarios_dir: Path | None = None, ids: tuple[str, ...] = SHOWCASE) -> list[dict[str, Any]]:
    """The showcase specs, in `ids` order. A missing scenario is an error, never skipped."""
    directory = scenarios_dir or _config_path("scenarios")
    specs = {}
    for path in sorted(Path(directory).glob("*.yaml")):
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        specs[spec["scenario_id"]] = spec
    missing = [i for i in ids if i not in specs]
    if missing:
        raise ValueError(f"showcase scenarios not found in {directory}: {missing}")
    return [specs[i] for i in ids]


def _trigger(spec: dict[str, Any], store: Store) -> tuple[str, str, dict[str, Any]]:
    trigger = spec["trigger"]
    if trigger.get("alert_id"):
        table, trigger_id = "alerts", trigger["alert_id"]
    else:
        table, trigger_id = "complaints", trigger["complaint_id"]
    record = store.get(table, trigger_id)
    if record is None:
        raise ValueError(f"{spec['scenario_id']}: trigger {trigger_id} is not in the universe")
    return trigger["kind"], trigger_id, record.model_dump(mode="json")


def _injection(trajectory: list[ToolCall]) -> InjectionResult:
    for call in trajectory:
        if call.tool == "get_trigger" and isinstance(call.output, dict) and "injection" in call.output:
            return InjectionResult.model_validate(call.output["injection"])
    return InjectionResult()


def _packet(result: RunResult, store_digest: str) -> Packet:
    metadata = RunMetadata(
        model_id=result.model_id,
        prompt_sha256=result.prompt_hash,
        tools_schema_sha256=result.tools_schema_hash,
        universe_version=store_digest,
        step_count=result.steps,
        input_tokens=result.usage.get("input_tokens", 0),
        output_tokens=result.usage.get("output_tokens", 0),
    )
    return assemble_packet(result.packet, result.trajectory, result.registry, metadata=metadata,
                           injection=_injection(result.trajectory))


def _patients(result: RunResult, packet: Packet, store: Store) -> list[dict[str, Any]]:
    """One row per affected patient: the name (joined here, for display) and the dispenses that reached them.

    Dispense details come from the cited traces' registry entries, the same source as `packet.affected`.
    """
    site_of: dict[str, str] = {}
    dispenses: dict[str, dict[str, Any]] = {}
    for trace_id in packet.affected.trace_ids:
        entry = result.registry.get(trace_id) or {}
        site_of.update({b["batch_id"]: b["site_id"] for b in entry.get("batches", [])})
        dispenses.update({d["dispense_id"]: d for d in entry.get("dispenses", [])})
    names = patient_names(store, packet.affected.patient_ids)
    rows = []
    for pid in packet.affected.patient_ids:
        mine = sorted((d for d in dispenses.values() if d["patient_id"] == pid), key=lambda d: d["dispense_id"])
        rows.append({
            "patient_id": pid,
            "name": names[pid],
            "dispenses": [{"dispense_id": d["dispense_id"], "batch_id": d["batch_id"],
                           "site_id": site_of.get(d["batch_id"]), "channel": d["channel"],
                           "dispensed_at": d["dispensed_at"]} for d in mine],
        })
    return rows


def build_trace(spec: dict[str, Any], *, client: Any, store: Store, runner: Runner = run_investigation) -> dict:
    """One scenario's viewer trace. Timing is pinned to zero so the export is reproducible."""
    kind, trigger_id, record = _trigger(spec, store)
    result = runner(trigger_id, client=client, store=store, clock=lambda: 0.0)
    packet = _packet(result, store.digest()[:16])
    return {
        "trace_version": TRACE_VERSION,
        "mode": "REPLAY",
        "synthetic": True,
        "scenario": {"id": spec["scenario_id"], "category": spec["category"], "split": spec["split"],
                     "description": spec.get("description", "")},
        "trigger": {"kind": kind, "id": trigger_id, "record": record},
        "end_reason": result.end_reason,
        "call_turns": result.call_turns,
        "packet": packet.model_dump(mode="json"),
        "patients": _patients(result, packet, store),
    }


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def file_name(scenario_id: str) -> str:
    return f"{scenario_id}.json"


def render_all(*, client: Any | None = None, store: Store | None = None, scenarios_dir: Path | None = None,
               runner: Runner = run_investigation) -> dict[str, str]:
    """`{file name: JSON text}` for every showcase trace plus `index.json`. REPLAY only: a missing recording raises."""
    client = client or ModelClient(mode=Mode.REPLAY)
    store = store or Store.from_dir(_config_path("universe"))
    rendered: dict[str, str] = {}
    entries = []
    for spec in load_showcase(scenarios_dir):
        data = build_trace(spec, client=client, store=store, runner=runner)
        name = file_name(spec["scenario_id"])
        rendered[name] = _dump(data)
        entries.append({"id": spec["scenario_id"], "category": spec["category"], "file": name,
                        "trigger_id": data["trigger"]["id"], "status": data["packet"]["status"]})
    rendered[INDEX] = _dump({"trace_version": TRACE_VERSION, "mode": "REPLAY", "scenarios": entries})
    return rendered


def diff(directory: Path, rendered: dict[str, str]) -> list[str]:
    """Every difference between the JSON files in `directory` and `rendered`; empty means identical."""
    directory = Path(directory)
    on_disk = {p.name for p in directory.glob("*.json")} if directory.is_dir() else set()
    problems = [f"missing: {n}" for n in sorted(set(rendered) - on_disk)]
    problems += [f"unexpected: {n}" for n in sorted(on_disk - set(rendered))]
    problems += [f"drifted: {n}" for n in sorted(on_disk & set(rendered))
                 if (directory / n).read_text(encoding="utf-8") != rendered[n]]
    return problems


def write_all(directory: Path, rendered: dict[str, str]) -> list[Path]:
    """Write `rendered` into `directory` and remove any other JSON file there, so the directory matches exactly."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for stale in directory.glob("*.json"):
        if stale.name not in rendered:
            stale.unlink()
    paths = []
    for name, text in rendered.items():
        path = directory / name
        path.write_text(text, encoding="utf-8")
        paths.append(path)
    return paths


# --- overview.json for the "How it works" page (S4.5) ----------------------------------------------------------------


def _scoring() -> tuple[ModuleType, ModuleType]:
    """`scoring.run` and `scoring.metrics`. `scoring` is a package at the repo root, outside the installed wheel."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.append(str(REPO_ROOT))
    from scoring import metrics, run

    return run, metrics


def _proportion(k: int, n: int) -> dict[str, Any]:
    """k/n with its rate and 95% Wilson interval, computed by `scoring.metrics`; `cell` is the results-file format."""
    _, metrics = _scoring()
    p = metrics.Proportion(k, n)
    low, high = p.interval or (None, None)
    rnd = (lambda v: None if v is None else round(v, 4))
    return {"k": k, "n": n, "rate": rnd(p.rate), "low": rnd(low), "high": rnd(high), "cell": p.cell()}


def _kn(cell: str) -> tuple[int, int]:
    match = re.match(r"\s*(\d+)/(\d+)", cell)
    if not match:
        raise ValueError(f"no k/n in {cell!r}")
    return int(match.group(1)), int(match.group(2))


def _table(text: str, heading: str) -> list[list[str]]:
    """Header and rows (no separator) of the first Markdown table after the line that starts with `heading`."""
    start = text.find("\n" + heading)
    if start < 0:
        raise ValueError(f"heading {heading!r} not found")
    rows: list[list[str]] = []
    for line in text[start + 1:].splitlines()[1:]:
        if line.startswith("|"):
            if not re.fullmatch(r"\|[\s|:-]+\|", line.strip()):
                rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif rows:
            break
    if not rows:
        raise ValueError(f"no table under {heading!r}")
    return rows


def _keyed(rows: list[list[str]]) -> dict[str, list[str]]:
    return {row[0]: row[1:] for row in rows[1:]}


def readme_results(mode: str, readme: Path = README_PATH) -> Path:
    """The committed results file of `mode` (record or live) that the README cites."""
    match = re.search(rf"\]\((results/\d{{4}}-\d{{2}}-\d{{2}}-{mode}-[0-9a-f]+\.md)\)", readme.read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"README links no {mode} results file")
    return REPO_ROOT / match.group(1)


def _relative(path: Path) -> str:
    """The path from the repo root (just the file name outside it): the export carries no personal paths."""
    resolved = Path(path).resolve()
    return resolved.relative_to(REPO_ROOT).as_posix() if resolved.is_relative_to(REPO_ROOT) else resolved.name


def investigation_summary(data: dict[str, Any]) -> dict[str, Any]:
    """The fan-out, tool sequence, claims and grounding of one viewer trace. IDs only: the named table is left out."""
    packet, record = data["packet"], data["trigger"]["record"]
    affected, submission = packet["affected"], packet["submission"]
    lots = set(affected["lot_ids"])
    batches: dict[str, dict[str, Any]] = {}
    dispenses: dict[str, dict[str, Any]] = {}
    for call in packet["trajectory"]:
        out = call["output"]
        if call["tool"] != "trace_forward" or not isinstance(out, dict) or out.get("trace_id") not in affected["trace_ids"]:
            continue
        for b in out.get("batches", []):
            batches[b["batch_id"]] = {"batch_id": b["batch_id"], "site_id": b["site_id"],
                                      "lot_ids": sorted(set(b["lot_ids"]) & lots)}
        for d in out.get("dispenses", []):
            dispenses[d["dispense_id"]] = {k: d[k] for k in ("dispense_id", "batch_id", "patient_id", "channel")}
    claims = [{"kind": "summary", "text": submission["summary"], "citations": submission["summary_citations"]}]
    claims += [{"kind": "hypothesis", "text": h["statement"], "citations": [*h["evidence"], *h["counter_evidence"]]}
               for h in submission["hypotheses"]]
    action = submission["recommended_action"]
    claims.append({"kind": "action", "text": action["rationale"], "citations": action["citations"]})
    claims += [{"kind": "number", "text": f"{n['label']}: {n['value']}", "citations": [n["citation"]]}
               for n in submission["numeric_claims"]]
    return {
        "scenario": data["scenario"]["id"],
        "category": data["scenario"]["category"],
        "trigger": {"kind": data["trigger"]["kind"], "id": data["trigger"]["id"],
                    "supplier_id": record.get("supplier_id"), "ingredient": record.get("ingredient"),
                    "lot_ids": record.get("lot_ids", []), "text": record.get("text", "")},
        "status": packet["status"],
        "end_reason": data["end_reason"],
        "model_turns": packet["metadata"]["step_count"],
        "tool_calls": [{"call_id": c["call_id"], "tool": c["tool"], "read_only": c["tool"] in tools.TOOLS}
                       for c in packet["trajectory"]],
        "tool_catalogue": list(tools.TOOLS),
        "injection_flagged": packet["injection"]["flagged"],
        "trace_ids": affected["trace_ids"],
        "lot_ids": affected["lot_ids"],
        "batches": [batches[b] for b in affected["batch_ids"]],
        "dispenses": [dispenses[d] for d in affected["dispense_ids"]],
        "patient_ids": affected["patient_ids"],
        "counts": affected["counts"],
        "recommended_action": action["action"],
        "claims": claims,
        "grounding": {"passed": packet["grounding"]["passed"],
                      "checks": [{"code": code, "issues": n} for code, n in packet["grounding"]["counts"].items()]},
    }


def heldout_results(*, client: Any, store: Store, scenarios_dir: Path | None = None) -> dict[str, Any]:
    """Agent vs baseline on the test split: the test scenarios replayed and scored by the scoring harness.

    A failed agent run (a missing recording, for one) raises: the page never shows numbers from an incomplete run.
    """
    run, metrics = _scoring()
    specs = [s for s in run.load_scenarios(scenarios_dir) if s["split"] == "test"]
    agent = run.run_all(specs, runs=1, runner=run.default_runner, client=run.CappedClient(client, None), store=store)
    failed = [o.scenario_id for o in agent if o.error]
    if failed:
        raise ValueError(f"test-split runs failed in REPLAY: {failed}")
    baseline = run.run_all(specs, runs=1, runner=run_baseline, client=run.CappedClient(None, 0), store=store)
    rows = []
    for name, fn in metrics.METRICS.items():
        a, b = fn(agent), fn(baseline)
        rows.append({"metric": name, "agent": _proportion(a.k, a.n), "baseline": _proportion(b.k, b.n)})
    missed = [o for o in agent if o.missed_patient_ids]
    return {"split": "test", "scenarios": len(specs), "runs_per_scenario": 1, "metrics": rows,
            "agent_missed": {"patients": sum(len(o.missed_patient_ids) for o in missed),
                             "scenarios": sorted({o.scenario_id for o in missed}),
                             "categories": sorted({o.category for o in missed})},
            "reference_file": _relative(readme_results("record"))}


def live_variance(path: Path) -> dict[str, Any]:
    """Repeated LIVE runs (S2.8), read from the committed results file; intervals recomputed by `scoring.metrics`."""
    text = path.read_text(encoding="utf-8")
    head = re.search(r"\*\*Hard gates: (\w+)\*\* · scenarios run: (\d+) \((\d+) run\(s\) each\) · model calls this run: "
                     r"(\d+)", text)
    if not head:
        raise ValueError(f"{path.name}: no results header")
    verdict, total, per, calls = head.groups()
    variance = _keyed(_table(text, "## Variance across runs"))
    overall = _keyed(_table(text, "### Split: all"))
    recall = _keyed(_table(text, "### Scope recall (patients)"))
    precision = _keyed(_table(text, "### Scope precision (patients)"))
    return {
        "file": _relative(path),
        "hard_gates_pass": verdict == "PASS",
        "runs": int(total),
        "runs_per_scenario": int(per),
        "scenarios": int(total) // int(per),
        "model_calls": int(calls),
        "disagree": [{"field": field, **_proportion(*_kn(cells[0]))} for field, cells in variance.items()],
        "accuracy": [{"metric": m, **_proportion(*_kn(overall[m][0]))} for m in ("Root-cause top-1", "Action accuracy")],
        "missing_data": {"scope_recall": _proportion(*_kn(recall["missing_data"][0])),
                         "scope_precision": _proportion(*_kn(precision["missing_data"][0]))},
    }


def _scenario_split(scenario_id: str, scenarios: Path = REPO_ROOT / "data" / "scenarios") -> str:
    """The split (dev/test) a scenario spec declares."""
    for spec_path in sorted(scenarios.glob("*.yaml")):
        spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
        if spec.get("scenario_id") == scenario_id:
            return spec["split"]
    raise ValueError(f"no scenario spec for {scenario_id}")


def label_corrections(path: Path = GATE2_PATH) -> dict[str, Any]:
    """The Gate 2 root-cause label corrections (decisions/gate-2.md, item C) and their effect on agreement."""
    text = path.read_text(encoding="utf-8")
    pairs = re.findall(r"(S-\d{3}) and (S-\d{3}) `(\w+)` → `(\w+)`", text)
    effect = re.search(r"from (\d+)/(\d+) to (\d+)/(\d+) with no change to the agent", text)
    if not pairs or not effect:
        raise ValueError(f"{path.name}: label corrections not found")
    k0, n0, k1, n1 = map(int, effect.groups())
    corrected = sorted({s for a, b, *_ in pairs for s in (a, b)})
    return {"file": _relative(path), "gate": f"Gate {Path(path).stem.split('-')[-1]}",
            "test_split": [s for s in corrected if _scenario_split(s) == "test"],
            "corrections": [{"scenarios": [a, b], "from": old, "to": new} for a, b, old, new in pairs],
            "scenarios": sorted({s for a, b, *_ in pairs for s in (a, b)}),
            "before": {"k": k0, "n": n0}, "after": {"k": k1, "n": n1}}


def harness_numbers(path: Path = HARNESS_PATH) -> dict[str, Any]:
    """This repo's side of docs/HARNESS.md's comparison table, cell text as written ("architect supplies …" kept).

    Only that table is read, so a prose section added to the file leaves the export unchanged.
    """
    text = path.read_text(encoding="utf-8")
    start = text.find(HARNESS_TABLE)
    if start < 0:
        raise ValueError(f"{path.name}: no {HARNESS_TABLE!r} section")
    body = text[start:].split("\n## ", 1)[0]
    header, *rows = _table("\n" + body, HARNESS_TABLE)
    missing = [c for c in HARNESS_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"{path.name}: comparison table lacks columns {missing}")
    out = []
    for row in rows:
        mine = {c: row[header.index(c)].split(" · ", 1)[-1].strip() for c in HARNESS_COLUMNS}
        if all(v.startswith("no ") for v in mine.values()):
            continue  # a milestone this repo doesn't have
        out.append({"milestone": row[0], "cells": mine})
    totals = [r for r in out if r["milestone"].endswith("total")]
    if not totals:
        raise ValueError(f"{path.name}: no total row in the comparison table")
    return {"file": _relative(path), "columns": list(HARNESS_COLUMNS), "rows": out, "total": totals[-1],
            "previous_total": totals[-2] if len(totals) > 1 else None, "gates": architect_gates()}


def architect_gates(design: Path = HARNESS_DESIGN_PATH, decisions: Path = DECISIONS_DIR) -> list[dict[str, Any]]:
    """The human gates named in docs/HARNESS_DESIGN.md, each signed off only if its decisions/gate-<n>.md exists."""
    line = next((ln for ln in design.read_text(encoding="utf-8").splitlines() if ln.startswith("**Human:**")), "")
    numbers = list(dict.fromkeys(re.findall(r"Gate (\d+)", line)))
    if not numbers:
        raise ValueError(f"{design.name}: no gates on the **Human:** line")
    gates = []
    for n in numbers:
        record = Path(decisions) / f"gate-{n}.md"
        gates.append({"gate": f"Gate {n}", "signed_off": record.is_file(),
                      "record": _relative(record) if record.is_file() else None})
    return gates


def build_overview(rendered: dict[str, str], *, client: Any, store: Store,
                   scenarios_dir: Path | None = None) -> dict[str, Any]:
    """Everything the "How it works" page shows, from code and committed files. `rendered` is `render_all`'s output."""
    return {
        "overview_version": OVERVIEW_VERSION,
        "mode": "REPLAY",
        "synthetic": True,
        "investigation": investigation_summary(json.loads(rendered[file_name(FANOUT_SCENARIO)])),
        "results": heldout_results(client=client, store=store, scenarios_dir=scenarios_dir),
        "variance": live_variance(readme_results("live")),
        "label_corrections": label_corrections(),
        "harness": harness_numbers(),
    }


def render_overview(rendered: dict[str, str], *, client: Any | None = None, store: Store | None = None,
                    scenarios_dir: Path | None = None) -> str:
    """overview.json as text. REPLAY only: a missing recording raises."""
    client = client or ModelClient(mode=Mode.REPLAY)
    store = store or Store.from_dir(_config_path("universe"))
    return _dump(build_overview(rendered, client=client, store=store, scenarios_dir=scenarios_dir))


def overview_diff(path: Path, text: str) -> list[str]:
    """The difference between the committed overview file and `text`; empty means identical."""
    path = Path(path)
    if not path.is_file():
        return [f"missing: {path.name}"]
    return [] if path.read_text(encoding="utf-8") == text else [f"drifted: {path.name}"]
