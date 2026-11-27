"""The investigation agent loop (SPEC §6).

A plain loop: the system prompt (prompts/investigate_v<PROMPT_VERSION>.md, verbatim) and the trigger ID go to the
model; the model returns tool calls; the harness runs them against the read-only store and logs each as `T<n>` with
input, output and timing; repeat until a valid `submit_packet` or MAX_STEPS model turns. The request for the last turn
carries a one-line notice that it is the last. Terminal states (`end_reason`):

- `submitted`: a `submit_packet` call validated → SUBMITTED.
- `budget`: MAX_STEPS turns ran without a valid submission → ESCALATED_BUDGET.
- `invalid_submit`: as `budget`, but the last turn's `submit_packet` was rejected → ESCALATED_BUDGET.
- `no_submit`: a turn with no tool call (the model stopped) → ESCALATED_BUDGET.

The agent never computes scope and never writes anything: it returns the model's `SubmitPacket`, the trajectory and
the run's trace registry. Packet assembly (scope from the registry, grounding) is `packet.py`'s job (S1.6).
This module must not import `audit`, `decision` or `names` (SPEC §3; tests/test_architecture.py).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from recall import tools
from recall.adapters.anthropic_client import strict_tools
from recall.adapters.cassette import canonical_json, sha256_hex
from recall.adapters.cassette import tools_schema_hash as _hash_tools
from recall.packet import ToolCall  # the trajectory entry packet assembly consumes (S1.6)
from recall.schema import SubmitPacket
from recall.store import Store
from recall.tools import TraceRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = REPO_ROOT / "prompts"
PROMPT_VERSION = 2  # prompt files are never edited; a change is a new investigate_v<n>.md


def prompt_path(version: int) -> Path:
    """The prompt file for a version; it must exist."""
    path = PROMPTS_DIR / f"investigate_v{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"no prompt version {version}: {path}")
    return path


PROMPT_PATH = prompt_path(PROMPT_VERSION)
TOOLS_DOC = REPO_ROOT / "docs" / "TOOLS.md"
MAX_STEPS = 12  # SPEC §6; config.toml [model] max_steps must agree (tested)
SUBMIT_TOOL = "submit_packet"


class RunStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    ESCALATED_BUDGET = "ESCALATED_BUDGET"


class RunResult(BaseModel):
    """What the loop hands to packet assembly. `registry` is per-run state and is left out of dumps."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    trigger_id: str
    status: RunStatus
    end_reason: str  # "submitted" | "budget" | "invalid_submit" | "no_submit" (module docstring)
    stop_reason: str | None  # the model's stop_reason on the last turn
    packet: SubmitPacket | None
    trajectory: list[ToolCall]
    call_turns: dict[str, int]  # call_id → the model turn (1..MAX_STEPS) that requested it
    submit_errors: list[str]
    steps: int
    usage: dict[str, int]
    model_id: str
    prompt_hash: str
    tools_schema_hash: str
    tools_version: str
    registry: TraceRegistry = Field(exclude=True)


class TurnClient(Protocol):
    """What the loop needs from a model client; `adapters.anthropic_client.ModelClient` is the real one."""

    config: Any  # has .model_id

    def turn(
        self, *, prompt_hash: str, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]: ...


# --- prompt and tool definitions ------------------------------------------------------------------------------------


def load_prompt(path: Path = PROMPT_PATH) -> tuple[str, str]:
    """The system prompt exactly as sent, and its SHA-256."""
    text = Path(path).read_text(encoding="utf-8")
    return text, sha256_hex(text)


_SECTION = re.compile(r"^### `([a-z_]+)`\n(.*?)\nInput schema\n```json\n(.*?)\n```", re.MULTILINE | re.DOTALL)


def load_tool_definitions(doc: Path = TOOLS_DOC) -> list[dict[str, Any]]:
    """The tools sent to the model: each TOOLS.md Input schema block verbatim, strict, in document order.

    The description is the section's prose paragraph. docs/TOOLS.md is frozen, so this is the single source.
    """
    text = Path(doc).read_text(encoding="utf-8")
    found = [
        {
            "name": name,
            "description": " ".join(prose.split()),
            "input_schema": json.loads(schema),
            "strict": True,
        }
        for name, prose, schema in _SECTION.findall(text)
    ]
    if not found or found[-1]["name"] != SUBMIT_TOOL:
        raise ValueError(f"{doc}: expected tool sections ending with {SUBMIT_TOOL}")
    return found


def tools_schema_hash(tool_defs: list[dict[str, Any]]) -> str:
    """Hash of the tools as the adapter sends them (strict on); equals ModelClient.tools_schema_hash."""
    return _hash_tools(strict_tools(tool_defs))


# --- the loop --------------------------------------------------------------------------------------------------------


def _tool_result(use_id: str, content: dict[str, Any], is_error: bool) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": use_id, "content": canonical_json(content)}
    if is_error:
        block["is_error"] = True
    return block


LAST_TURN_NOTICE = (
    "Budget: the next turn is your last. Call submit_packet in it with what you have; "
    "put anything unfinished in open_questions."
)


def run_investigation(
    trigger_id: str,
    *,
    client: TurnClient,
    store: Store,
    prompt_path: Path = PROMPT_PATH,
    clock: Callable[[], float] = time.perf_counter,
) -> RunResult:
    """Investigate one trigger. At most MAX_STEPS model turns; each turn may hold several tool calls."""
    system, prompt_hash = load_prompt(prompt_path)
    tool_defs = load_tool_definitions()
    registry = TraceRegistry()
    messages: list[dict[str, Any]] = [{"role": "user", "content": f"Trigger ID: {trigger_id}"}]
    trajectory: list[ToolCall] = []
    call_turns: dict[str, int] = {}
    submit_errors: list[str] = []
    usage = {"input_tokens": 0, "output_tokens": 0}
    submitted: SubmitPacket | None = None
    end_reason = "budget"
    stop_reason: str | None = None
    steps = 0

    while steps < MAX_STEPS and submitted is None:
        steps += 1
        reply = client.turn(prompt_hash=prompt_hash, system=system, messages=messages, tools=tool_defs)
        stop_reason = reply.get("stop_reason")
        for key in usage:
            usage[key] += int((reply.get("usage") or {}).get(key) or 0)
        content = reply.get("content") or []
        uses = [b for b in content if b.get("type") == "tool_use"]
        if not uses:
            end_reason = "no_submit"
            break
        messages.append({"role": "assistant", "content": content})  # verbatim: keeps any thinking blocks intact
        results: list[dict[str, Any]] = []
        rejected_this_turn = False
        for use in uses:
            if use["name"] == SUBMIT_TOOL:
                try:
                    candidate = SubmitPacket.model_validate(use["input"])
                except ValidationError as exc:
                    submit_errors.append(str(exc))
                    rejected_this_turn = True
                    results.append(_tool_result(use["id"], {"error": {"code": "INVALID_PACKET",
                                                                      "message": str(exc)}}, True))
                    continue
                submitted = submitted or candidate
                results.append(_tool_result(use["id"], {"accepted": True}, False))
                continue
            started = clock()
            output = tools.run_tool(store, registry, use["name"], use["input"])  # errors are outputs
            elapsed_ms = round((clock() - started) * 1000, 3)
            call = ToolCall(call_id=f"T{len(trajectory) + 1}", tool=use["name"], input=use["input"], output=output,
                            elapsed_ms=elapsed_ms)
            trajectory.append(call)
            call_turns[call.call_id] = steps
            results.append(_tool_result(use["id"], {"tool_call_id": call.call_id, "output": output},
                                        "error" in output))
        if submitted is None and steps == MAX_STEPS - 1:
            results.append({"type": "text", "text": LAST_TURN_NOTICE})  # after the tool results, as the API requires
        messages.append({"role": "user", "content": results})
        if submitted is None and steps == MAX_STEPS:
            end_reason = "invalid_submit" if rejected_this_turn else "budget"

    if submitted is not None:
        end_reason = "submitted"
    return RunResult(
        trigger_id=trigger_id,
        status=RunStatus.SUBMITTED if submitted is not None else RunStatus.ESCALATED_BUDGET,
        end_reason=end_reason,
        stop_reason=stop_reason,
        packet=submitted,
        trajectory=trajectory,
        call_turns=call_turns,
        submit_errors=submit_errors,
        steps=steps,
        usage=usage,
        model_id=client.config.model_id,
        prompt_hash=prompt_hash,
        tools_schema_hash=tools_schema_hash(tool_defs),
        tools_version=tools.TOOLS_VERSION,
        registry=registry,
    )
