"""Replay traces for the static viewer (SPEC §12): `recall trace` → viewer/traces/*.json.

Four showcase scenarios (vague alert, complaint to lot, red herring, injection) are investigated in REPLAY from the
committed recordings; the packet is assembled by code exactly as in scoring (scope from the run's trace registry),
and patient names are joined by `recall.names` at export, for display only. Timing is pinned to zero so the output
is byte-for-byte reproducible: tests/test_trace_drift.py regenerates every file and fails on any difference.

This module writes only the JSON files under the output directory. It never writes a decision or an audit record:
the viewer's decision buttons are simulated in the browser and save nothing.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from recall.adapters.anthropic_client import Mode, ModelClient
from recall.agent import RunResult, run_investigation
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
