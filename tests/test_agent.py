"""The agent loop (SPEC §6) driven by scripted fake model clients on tests/fixtures/mini/. No network anywhere.

The fakes return Messages API response dicts, so the loop sees exactly the shape the adapter hands it.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from recall import agent, tools
from recall import packet as packet_module
from recall.adapters.anthropic_client import Mode, ModelClient, ModelConfig
from recall.adapters.cassette import MissingRecordingError
from recall.agent import MAX_STEPS, RunStatus, run_investigation
from recall.schema import SubmitPacket
from recall.store import Store
from recall.tools import TraceRegistry

ROOT = Path(__file__).resolve().parents[1]
MINI = ROOT / "tests" / "fixtures" / "mini"
PROMPT = ROOT / "prompts" / "investigate_v1.md"
TOOLS_DOC = ROOT / "docs" / "TOOLS.md"
CONFIG = ModelConfig(model_id="fake-model", max_tokens=1000)


@pytest.fixture()
def store() -> Store:
    return Store.from_dir(MINI)


# --- scripted fakes ----------------------------------------------------------------------------------------------


def tool_use(name: str, args: dict[str, Any], use_id: str) -> dict[str, Any]:
    return {"type": "tool_use", "id": use_id, "name": name, "input": args}


def response(*blocks: dict[str, Any], stop: str = "tool_use") -> dict[str, Any]:
    return {
        "id": "msg_fake",
        "type": "message",
        "role": "assistant",
        "model": CONFIG.model_id,
        "content": list(blocks),
        "stop_reason": stop,
        "usage": {"input_tokens": 100, "output_tokens": 10},
    }


def packet(**overrides: Any) -> dict[str, Any]:
    base = {
        "summary": "Complaint traced to a lot; scope from the trace.",
        "scope_trace_ids": ["TR-1"],
        "hypotheses": [
            {"statement": "The lot caused it.", "likelihood": "medium", "root_cause": "undetermined", "evidence": ["T1"], "counter_evidence": []}
        ],
        "recommended_action": {"action": "RECALL_CANDIDATE", "rationale": "Patients received it.", "citations": ["T2"]},
        "numeric_claims": [],
        "open_questions": [],
    }
    return {**base, **overrides}


class ScriptedClient:
    """Returns the scripted responses in order and records every turn it was asked for."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.config = CONFIG
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def turn(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(json.loads(json.dumps(kwargs)))  # snapshot: the loop keeps appending to messages
        if not self.responses:
            raise AssertionError("the loop asked for more turns than were scripted")
        return self.responses.pop(0)


class LoopingClient:
    """Never submits: always asks for one more tool call."""

    def __init__(self) -> None:
        self.config = CONFIG
        self.calls = 0

    def turn(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return response(tool_use("trace_backward", {"dispense_id": "D-00002"}, f"toolu_{self.calls}"))


def happy_script() -> list[dict[str, Any]]:
    return [
        response(
            tool_use("trace_backward", {"dispense_id": "D-00002"}, "toolu_a"),
            tool_use("trace_forward", {"lot_ids": ["LOT-0001"]}, "toolu_b"),
        ),
        response({"type": "text", "text": "Submitting."}, tool_use("submit_packet", packet(), "toolu_c")),
    ]


def tool_results(message: dict[str, Any]) -> list[dict[str, Any]]:
    assert message["role"] == "user"
    return [b for b in message["content"] if b["type"] == "tool_result"]


# --- tool schemas and hashes --------------------------------------------------------------------------------------


def _doc_input_schemas() -> dict[str, dict[str, Any]]:
    """Parsed straight from TOOLS.md, line by line, independently of agent.py's parser."""
    out: dict[str, dict[str, Any]] = {}
    lines = TOOLS_DOC.read_text(encoding="utf-8").splitlines()
    name = None
    for i, line in enumerate(lines):
        if line.startswith("### `"):
            name = line[5:].split("`")[0]
        if line == "Input schema" and lines[i + 1] == "```json":
            end = lines.index("```", i + 2)
            out[name] = json.loads("\n".join(lines[i + 2 : end]))
    return out


def test_tools_sent_are_the_tools_md_input_schemas_strict() -> None:
    sent = agent.load_tool_definitions()
    expected = _doc_input_schemas()
    assert [t["name"] for t in sent] == list(expected)
    assert sent[-1]["name"] == "submit_packet"
    for tool in sent:
        assert tool["input_schema"] == expected[tool["name"]]
        assert tool["strict"] is True
        assert tool["description"].strip()


def _count(node: Any, key: str) -> int:
    if isinstance(node, dict):
        return (key in node) + sum(_count(v, key) for v in node.values())
    if isinstance(node, list):
        return sum(_count(v, key) for v in node)
    return 0


def _optional_params(node: Any) -> int:
    if isinstance(node, dict):
        own = len(set(node.get("properties", {})) - set(node.get("required", []))) if "properties" in node else 0
        return own + sum(_optional_params(v) for v in node.values())
    if isinstance(node, list):
        return sum(_optional_params(v) for v in node)
    return 0


def test_tool_set_is_within_the_api_strict_mode_limits() -> None:
    """Structured-outputs explicit limits per request: 20 strict tools, 24 optional params, 16 union params."""
    sent = agent.load_tool_definitions()
    schemas = [t["input_schema"] for t in sent]
    assert len(sent) <= 20
    assert _optional_params(schemas) <= 24
    assert _count(schemas, "anyOf") <= 16


def test_prompt_hash_and_tools_schema_hash_are_recorded(store: Store) -> None:
    client = ScriptedClient(happy_script())
    result = run_investigation("C-001", client=client, store=store)

    text = PROMPT.read_text(encoding="utf-8")
    assert result.prompt_hash == hashlib.sha256(text.encode("utf-8")).hexdigest()
    real = ModelClient(CONFIG, mode=Mode.REPLAY, cassette_dir=ROOT / "nonexistent")
    assert result.tools_schema_hash == real.tools_schema_hash(agent.load_tool_definitions())
    assert result.model_id == CONFIG.model_id
    assert result.tools_version == tools.TOOLS_VERSION
    for call in client.calls:
        assert call["system"] == text  # the prompt file verbatim; per-run content goes in messages
        assert call["prompt_hash"] == result.prompt_hash
        assert call["tools"] == agent.load_tool_definitions()


def test_step_cap_is_twelve_and_matches_config() -> None:
    config = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    assert MAX_STEPS == 12 == config["model"]["max_steps"]


# --- the loop end to end -------------------------------------------------------------------------------------------


def test_scripted_run_end_to_end(store: Store) -> None:
    client = ScriptedClient(happy_script())
    result = run_investigation("C-001", client=client, store=store)

    assert result.status is RunStatus.SUBMITTED
    assert result.packet == SubmitPacket.model_validate(packet())
    assert result.steps == 2
    assert [(c.call_id, c.tool) for c in result.trajectory] == [("T1", "trace_backward"), ("T2", "trace_forward")]
    assert result.call_turns == {"T1": 1, "T2": 1}
    assert result.trajectory[0].output == tools.trace_backward(store, "D-00002")
    assert result.trajectory[1].output == tools.trace_forward(store, TraceRegistry(), ["LOT-0001"])
    assert result.registry.ids() == ["TR-1"]
    assert result.usage == {"input_tokens": 200, "output_tokens": 20}

    first = client.calls[0]["messages"]
    assert first == [{"role": "user", "content": "Trigger ID: C-001"}]
    second = client.calls[1]["messages"]
    assert second[1] == {"role": "assistant", "content": happy_script()[0]["content"]}  # appended verbatim
    results = tool_results(second[2])
    assert [r["tool_use_id"] for r in results] == ["toolu_a", "toolu_b"]
    for r, call in zip(results, result.trajectory, strict=True):
        assert json.loads(r["content"]) == {"tool_call_id": call.call_id, "output": call.output}


def test_trajectory_logs_input_output_and_timing(store: Store) -> None:
    ticks = iter(range(100))
    result = run_investigation("C-001", client=ScriptedClient(happy_script()), store=store, clock=lambda: next(ticks))
    first = result.trajectory[0]
    assert first.input == {"dispense_id": "D-00002"}
    assert first.elapsed_ms == 1000.0  # one tick of the injected clock per call
    dumped = result.model_dump(mode="json")
    assert "registry" not in dumped
    assert dumped["trajectory"][0]["call_id"] == "T1"


def test_trajectory_entries_have_exactly_the_packet_tool_call_fields(store: Store) -> None:
    """Entries are S1.6's packet.ToolCall (extra=forbid), so packet assembly consumes them unchanged."""
    result = run_investigation("C-001", client=ScriptedClient(happy_script()), store=store)
    assert set(packet_module.ToolCall.model_fields) == {"call_id", "tool", "input", "output", "elapsed_ms"}
    for call in result.trajectory:
        assert type(call) is packet_module.ToolCall
    for entry in result.model_dump(mode="json")["trajectory"]:
        assert set(entry) == set(packet_module.ToolCall.model_fields)
        assert packet_module.ToolCall.model_validate(entry).call_id == entry["call_id"]


def test_run_does_not_change_the_store(store: Store) -> None:
    before = store.digest()
    run_investigation("C-001", client=ScriptedClient(happy_script()), store=store)
    assert store.digest() == before


# --- escalation ---------------------------------------------------------------------------------------------------


def test_budget_exhaustion_escalates_after_exactly_twelve_turns(store: Store) -> None:
    client = LoopingClient()
    result = run_investigation("C-001", client=client, store=store)
    assert result.status is RunStatus.ESCALATED_BUDGET
    assert client.calls == MAX_STEPS
    assert result.steps == MAX_STEPS
    assert result.packet is None
    assert [c.call_id for c in result.trajectory] == [f"T{n}" for n in range(1, MAX_STEPS + 1)]
    assert result.end_reason == "budget"


def test_stop_without_submit_packet_escalates(store: Store) -> None:
    client = ScriptedClient([response({"type": "text", "text": "I think it is fine."}, stop="end_turn")])
    result = run_investigation("C-001", client=client, store=store)
    assert result.status is RunStatus.ESCALATED_BUDGET
    assert result.steps == 1
    assert result.packet is None
    assert result.end_reason == "no_submit"
    assert result.stop_reason == "end_turn"


def test_invalid_submit_is_returned_to_the_model_and_a_valid_retry_submits(store: Store) -> None:
    too_long = packet(summary=" ".join(["word"] * 121))
    client = ScriptedClient(
        [
            response(tool_use("trace_forward", {"lot_ids": ["LOT-0001"]}, "toolu_a")),
            response(tool_use("submit_packet", too_long, "toolu_b")),
            response(tool_use("submit_packet", packet(), "toolu_c")),
        ]
    )
    result = run_investigation("C-001", client=client, store=store)
    assert result.status is RunStatus.SUBMITTED
    assert len(result.submit_errors) == 1
    [rejected] = tool_results(client.calls[2]["messages"][-1])
    assert rejected["tool_use_id"] == "toolu_b"
    assert rejected["is_error"] is True
    assert [c.tool for c in result.trajectory] == ["trace_forward"]  # submit_packet is never a T<n> call


def test_invalid_submit_on_the_last_turn_escalates(store: Store) -> None:
    script = [response(tool_use("trace_forward", {"lot_ids": ["LOT-0001"]}, f"toolu_{n}")) for n in range(11)]
    script.append(response(tool_use("submit_packet", packet(recommended_action={"action": "NOPE"}), "toolu_x")))
    result = run_investigation("C-001", client=ScriptedClient(script), store=store)
    assert result.status is RunStatus.ESCALATED_BUDGET
    assert result.packet is None
    assert result.steps == MAX_STEPS
    assert len(result.submit_errors) == 1


# --- tool errors are outputs ---------------------------------------------------------------------------------------


def test_tool_errors_are_logged_outputs(store: Store) -> None:
    client = ScriptedClient(
        [
            response(
                tool_use("trace_backward", {"dispense_id": "D-99999"}, "toolu_a"),
                tool_use("no_such_tool", {}, "toolu_b"),
                tool_use("trace_backward", {"wrong_key": "D-00002"}, "toolu_c"),
            ),
            response(tool_use("submit_packet", packet(scope_trace_ids=[]), "toolu_d")),
        ]
    )
    result = run_investigation("C-001", client=client, store=store)
    codes = [c.output["error"]["code"] for c in result.trajectory]
    assert codes == ["NOT_FOUND", "INVALID_INPUT", "INVALID_INPUT"]
    assert [c.call_id for c in result.trajectory] == ["T1", "T2", "T3"]
    assert all(r["is_error"] is True for r in tool_results(client.calls[1]["messages"][-1]))


def test_get_env_readings_with_from_and_to_runs_through_the_loop(store: Store) -> None:
    """The model's `from`/`to` keys (TOOLS.md) reach the tool; the output matches the shared dispatcher's."""
    args = {"room_id": "RM-1-1", "from": "2026-10-01", "to": "2026-10-31"}
    client = ScriptedClient(
        [
            response(tool_use("get_env_readings", args, "toolu_a")),
            response(tool_use("submit_packet", packet(scope_trace_ids=[]), "toolu_b")),
        ]
    )
    result = run_investigation("C-001", client=client, store=store)
    [call] = result.trajectory
    assert "error" not in call.output
    assert call.output == tools.run_tool(store, TraceRegistry(), "get_env_readings", args)
    assert call.output["count"] >= 1  # the fixture has a reading in RM-1-1 that month


# --- with the real adapter: RECORD once, then REPLAY reproduces the run ---------------------------------------------


class _FakeSdkMessage:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._payload))


class _FakeSdk:
    """Stands in for the SDK client inside a RECORD-mode ModelClient: no network."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.messages = self
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> _FakeSdkMessage:
        self.requests.append(request)
        return _FakeSdkMessage(self.responses.pop(0))


def _comparable(result: agent.RunResult) -> dict[str, Any]:
    dumped = result.model_dump(mode="json")
    for call in dumped["trajectory"]:
        call.pop("elapsed_ms")
    return dumped


def test_record_then_replay_reproduces_the_run(tmp_path: Path, store: Store) -> None:
    recorder = ModelClient(CONFIG, mode=Mode.RECORD, cassette_dir=tmp_path)
    sdk = _FakeSdk(happy_script())
    recorder._live = sdk
    recorded = run_investigation("C-001", client=recorder, store=store)
    assert len(list(tmp_path.glob("*.json"))) == 2  # one recording per model turn
    for request in sdk.requests:
        assert set(request) == {"model", "max_tokens", "system", "messages", "tools", "tool_choice"}
        assert request["tool_choice"] == {"type": "auto"}

    replayer = ModelClient(CONFIG, mode=Mode.REPLAY, cassette_dir=tmp_path)
    replayed = run_investigation("C-001", client=replayer, store=Store.from_dir(MINI))
    assert _comparable(replayed) == _comparable(recorded)


def test_replay_without_a_recording_fails(tmp_path: Path, store: Store) -> None:
    replayer = ModelClient(CONFIG, mode=Mode.REPLAY, cassette_dir=tmp_path)
    with pytest.raises(MissingRecordingError):
        run_investigation("C-001", client=replayer, store=store)


def test_agent_source_names_no_forbidden_module() -> None:
    source = (ROOT / "src" / "recall" / "agent.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(audit|decision|names)\b", "\n".join(
        line for line in source.splitlines() if line.lstrip().startswith(("import ", "from "))
    ))
