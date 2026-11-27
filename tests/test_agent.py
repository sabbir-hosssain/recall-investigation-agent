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
PROMPTS = sorted((ROOT / "prompts").glob("investigate_v*.md"), key=lambda p: int(p.stem.rsplit("_v", 1)[1]))
PROMPT = PROMPTS[-1]  # the loop sends the newest prompt version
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
    assert result.end_reason == "invalid_submit"


# --- every terminal state (S2.4) ----------------------------------------------------------------------------------


def _filler(n: int) -> list[dict[str, Any]]:
    return [response(tool_use("trace_backward", {"dispense_id": "D-00002"}, f"toolu_f{i}")) for i in range(n)]


def _bad_submit(use_id: str) -> dict[str, Any]:
    return response(tool_use("submit_packet", packet(recommended_action={"action": "NOPE"}), use_id))


TERMINAL_CASES = {
    "submitted": (happy_script(), RunStatus.SUBMITTED, "submitted", 2),
    "submitted_on_the_last_turn": (
        _filler(MAX_STEPS - 1) + [response(tool_use("submit_packet", packet(), "toolu_s"))],
        RunStatus.SUBMITTED, "submitted", MAX_STEPS,
    ),
    "step_cap": (_filler(MAX_STEPS), RunStatus.ESCALATED_BUDGET, "budget", MAX_STEPS),
    "stop_without_submit": (
        [response({"type": "text", "text": "Done."}, stop="end_turn")], RunStatus.ESCALATED_BUDGET, "no_submit", 1,
    ),
    "stop_on_max_tokens_without_tool_use": (
        [response({"type": "text", "text": "Thinking about"}, stop="max_tokens")],
        RunStatus.ESCALATED_BUDGET, "no_submit", 1,
    ),
    "malformed_submit_then_stop": (
        [_bad_submit("toolu_x"), response({"type": "text", "text": "Cannot."}, stop="end_turn")],
        RunStatus.ESCALATED_BUDGET, "no_submit", 2,
    ),
    "malformed_submit_until_the_cap": (
        [_bad_submit(f"toolu_x{i}") for i in range(MAX_STEPS)], RunStatus.ESCALATED_BUDGET, "invalid_submit", MAX_STEPS,
    ),
    "malformed_submit_then_valid_retry": (
        [_bad_submit("toolu_x"), response(tool_use("submit_packet", packet(), "toolu_y"))],
        RunStatus.SUBMITTED, "submitted", 2,
    ),
}


@pytest.mark.parametrize("case", list(TERMINAL_CASES))
def test_every_terminal_state(case: str, store: Store) -> None:
    script, status, end_reason, steps = TERMINAL_CASES[case]
    client = ScriptedClient(script)
    result = run_investigation("C-001", client=client, store=store)
    assert result.status is status
    assert result.end_reason == end_reason
    assert result.steps == steps == len(client.calls)
    assert (result.packet is not None) is (status is RunStatus.SUBMITTED)
    assert not client.responses  # the loop consumed exactly the scripted turns
    assert result.steps <= MAX_STEPS


def test_only_the_last_turn_request_carries_the_budget_notice(store: Store) -> None:
    client = ScriptedClient(_filler(MAX_STEPS))
    run_investigation("C-001", client=client, store=store)
    notices = []
    for call in client.calls:
        last = call["messages"][-1]
        texts = [b["text"] for b in last["content"] if isinstance(b, dict) and b.get("type") == "text"]
        notices.append(texts)
    assert all(not t for t in notices[:-1])
    assert len(notices[-1]) == 1 and "submit_packet" in notices[-1][0]
    last_content = client.calls[-1]["messages"][-1]["content"]
    assert last_content[-1]["type"] == "text"  # tool results first, then the notice
    assert all(b["type"] == "tool_result" for b in last_content[:-1])


def test_a_run_that_submits_early_never_sees_the_budget_notice(store: Store) -> None:
    client = ScriptedClient(happy_script())
    run_investigation("C-001", client=client, store=store)
    for call in client.calls:
        for message in call["messages"]:
            if isinstance(message["content"], list):
                assert all(b.get("type") != "text" for b in message["content"] if message["role"] == "user")


# --- missing batch records ----------------------------------------------------------------------------------------


def test_missing_batch_record_reaches_the_model_and_an_escalation_submits_grounded(store: Store) -> None:
    """B-00003 (dispensed as D-00004) has a missing record in the mini fixture."""
    escalation = packet(
        summary="The batch record for the dispensed batch is missing, so the scope cannot be established.",
        summary_citations=["T1", "T2"],
        scope_trace_ids=[],
        hypotheses=[{"statement": "The record for B-00003 is missing; the cause cannot be determined.",
                     "likelihood": "medium", "root_cause": "undetermined", "evidence": ["T2"],
                     "counter_evidence": []}],
        recommended_action={"action": "ESCALATE_INSUFFICIENT_DATA",
                            "rationale": "B-00003 has no usable record.", "citations": ["T2"]},
        open_questions=[{"question": "Which lots went into B-00003?", "citations": ["T2"]}],
    )
    client = ScriptedClient(
        [
            response(tool_use("trace_backward", {"dispense_id": "D-00004"}, "toolu_a")),
            response(tool_use("get_batch_record", {"batch_id": "B-00003"}, "toolu_b")),
            response(tool_use("submit_packet", escalation, "toolu_c")),
        ]
    )
    result = run_investigation("C-001", client=client, store=store)
    assert result.status is RunStatus.SUBMITTED
    assert result.trajectory[0].output["ingredient_lots"] is None
    assert result.trajectory[1].output == {"batch_id": "B-00003", "status": "missing"}
    assembled = packet_module.assemble_packet(
        result.packet, result.trajectory, result.registry,
        metadata=packet_module.RunMetadata.model_validate(_metadata(result)),
    )
    assert assembled.grounding.passed, assembled.grounding.issues
    assert assembled.submission.recommended_action.action.value == "ESCALATE_INSUFFICIENT_DATA"


def _metadata(result: agent.RunResult) -> dict[str, Any]:
    return {
        "model_id": result.model_id,
        "prompt_sha256": result.prompt_hash,
        "tools_schema_sha256": result.tools_schema_hash,
        "universe_version": "mini-fixture",
        "step_count": result.steps,
        "input_tokens": result.usage["input_tokens"],
        "output_tokens": result.usage["output_tokens"],
    }


# --- prompt versions ----------------------------------------------------------------------------------------------

PROMPT_V1_SHA256 = "aac3b41e6dc5213e209ae197b5d91326b40a7201dac4283d839653aa08a496e7"  # as merged in S1.5 (#37)


def test_prompt_v1_is_unchanged() -> None:
    assert hashlib.sha256((ROOT / "prompts" / "investigate_v1.md").read_bytes()).hexdigest() == PROMPT_V1_SHA256


PROMPT_V2_SHA256 = "777a836e8bd5f94fe39d61591e16d8f0a475c1116995c6cf3ecc4336ab3a893a"  # as merged in S2.4 (#13)


def test_prompt_v2_is_unchanged() -> None:
    assert hashlib.sha256((ROOT / "prompts" / "investigate_v2.md").read_bytes()).hexdigest() == PROMPT_V2_SHA256


def test_current_prompt_says_an_undetermined_cause_is_not_a_reason_to_stand_down() -> None:
    """S2.7 (#16): with patients in scope and nothing ruling the lot out, the guidance points to containment."""
    text = PROMPT.read_text(encoding="utf-8")
    sections = [s for s in re.split(r"\n(?=#)", text) if "undetermined" in s and "MONITOR" in s]
    assert any("QUARANTINE_LOTS" in s and "RECALL_CANDIDATE" in s and "CLOSE_NO_IMPACT" in s for s in sections)


def test_prompt_versions_are_contiguous_and_distinct() -> None:
    versions = [int(p.stem.rsplit("_v", 1)[1]) for p in PROMPTS]
    assert versions == list(range(1, len(versions) + 1))
    assert len({p.read_bytes() for p in PROMPTS}) == len(PROMPTS)


def test_the_loop_sends_the_newest_prompt_by_default() -> None:
    assert agent.PROMPT_PATH == PROMPT
    assert agent.prompt_path(agent.PROMPT_VERSION) == PROMPT


def test_unknown_prompt_version_fails_loudly() -> None:
    with pytest.raises(FileNotFoundError):
        agent.prompt_path(len(PROMPTS) + 1)


@pytest.mark.parametrize("path", PROMPTS, ids=lambda p: p.stem)
def test_prompts_name_only_real_tools(path: Path) -> None:
    named = set(re.findall(r"`([a-z]+_[a-z_]+)`", path.read_text(encoding="utf-8")))
    real = set(_doc_input_schemas())
    fields = set(SubmitPacket.model_fields) | {"tool_call_id", "trace_id", "untrusted_text", "numeric_claims",
                                               "counter_evidence", "root_cause"}
    tool_like = {n for n in named if n not in fields and not n.isupper()}
    assert tool_like <= real, tool_like - real


def test_current_prompt_routes_missing_batch_records_to_escalation() -> None:
    """AC: a missing batch record leads to an escalation path in the prompt guidance."""
    text = PROMPT.read_text(encoding="utf-8")
    missing = [s for s in re.split(r"\n(?=#)", text) if "missing" in s.lower()]
    assert any("ESCALATE_INSUFFICIENT_DATA" in s and "get_batch_record" in s for s in missing)


def test_run_with_an_explicit_prompt_version_sends_that_file(store: Store) -> None:
    v1 = agent.prompt_path(1)
    client = ScriptedClient(happy_script())
    result = run_investigation("C-001", client=client, store=store, prompt_path=v1)
    text = v1.read_text(encoding="utf-8")
    assert all(call["system"] == text for call in client.calls)
    assert result.prompt_hash == hashlib.sha256(text.encode("utf-8")).hexdigest()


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
