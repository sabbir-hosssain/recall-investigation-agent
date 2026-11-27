"""Anthropic client wrapper for multi-turn tool use, with REPLAY / RECORD / LIVE modes (SPEC §6).

REPLAY (default) reads recordings only and never builds a live client, so CI has no network path.
RECORD calls the model and saves one recording per turn; LIVE calls the model and saves nothing.
Every request is model + max_tokens + system + messages + strict tools + tool_choice auto. No sampling
parameters are ever sent (H11). Ported from compound-intake-demo `src/intake/adapters/anthropic_client.py`.
"""

import json
import os
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from recall.adapters.cassette import Cassette, canonical_json, recording_key, sha256_hex, tools_schema_hash

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = REPO_ROOT / "config.toml"
MODE_ENV = "RECALL_MODE"
TOOL_CHOICE: dict[str, str] = {"type": "auto"}


class Mode(StrEnum):
    REPLAY = "REPLAY"
    RECORD = "RECORD"
    LIVE = "LIVE"


def get_mode() -> Mode:
    """Mode from RECALL_MODE (case-insensitive). Unset or empty means REPLAY; anything unknown raises."""
    raw = os.environ.get(MODE_ENV, "").strip().upper()
    if not raw:
        return Mode.REPLAY
    try:
        return Mode(raw)
    except ValueError:
        allowed = ", ".join(m.value for m in Mode)
        raise ValueError(f"{MODE_ENV}={raw!r} is not one of {allowed}") from None


class ModelConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_id: str = Field(min_length=1)
    max_tokens: int = Field(gt=0)


def _read_config(path: Path) -> dict[str, Any]:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


def load_model_config(path: Path = CONFIG_PATH) -> ModelConfig:
    model = _read_config(path)["model"]
    return ModelConfig(model_id=model["model_id"], max_tokens=model["max_tokens"])


def default_cassette_dir(path: Path = CONFIG_PATH) -> Path:
    return REPO_ROOT / _read_config(path)["paths"]["cassettes"]


def strict_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies of the tool definitions with strict mode on. A tool explicitly marked non-strict is an error."""
    out = []
    for tool in tools:
        if tool.get("strict", True) is not True:
            raise ValueError(f"tool {tool.get('name')!r} is marked non-strict; every tool is sent strict")
        out.append({**tool, "strict": True})
    return out


def build_request(
    config: ModelConfig, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
) -> dict[str, Any]:
    """The full Messages API request for one turn. This is the only request shape the adapter sends."""
    return {
        "model": config.model_id,
        "max_tokens": config.max_tokens,
        "system": system,
        "messages": messages,
        "tools": strict_tools(tools),
        "tool_choice": dict(TOOL_CHOICE),
    }


KEYED_FIELDS = frozenset({"model", "system", "messages", "tools"})


def request_settings(request: dict[str, Any]) -> dict[str, Any]:
    """Every request field not covered by the recording key (model, prompt_hash of system, tools hash, messages).

    Round-tripped through canonical JSON so it compares equal to what a recording reads back from disk.
    """
    return json.loads(canonical_json({k: v for k, v in request.items() if k not in KEYED_FIELDS}))


def _make_live_client(**sdk_kwargs: Any) -> Any:
    """The only place a network client is built. Imported lazily so REPLAY never touches it."""
    import anthropic

    return anthropic.Anthropic(**sdk_kwargs)


class ModelClient:
    """Sends one model turn (system + full message history + tools) and returns the response as a plain dict.

    `max_retries` is handed to the SDK client when RECORD or LIVE builds it; None keeps the SDK default.
    """

    def __init__(
        self,
        config: ModelConfig | None = None,
        *,
        mode: Mode | None = None,
        cassette_dir: Path | None = None,
        max_retries: int | None = None,
    ) -> None:
        if max_retries is not None and max_retries < 0:
            raise ValueError(f"max_retries must be >= 0 or None, got {max_retries}")
        self.config = config or load_model_config()
        self.mode = mode or get_mode()
        self.cassette = Cassette(cassette_dir or default_cassette_dir())
        self.max_retries = max_retries
        self._live: Any = None

    def tools_schema_hash(self, tools: list[dict[str, Any]]) -> str:
        """The schema hash of `tools` as this client sends them (strict on); the agent records it in the packet."""
        return tools_schema_hash(strict_tools(tools))

    def turn(
        self,
        *,
        prompt_hash: str,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """One model turn.

        `prompt_hash` must be the SHA-256 of `system` exactly as sent, so the system text is bound into the key.
        `messages` must be plain JSON (dicts), so the recording key is canonical; anything else raises TypeError
        before any call or write.
        """
        if sha256_hex(system) != prompt_hash:
            raise ValueError("prompt_hash is not the SHA-256 of the system text being sent")
        request = build_request(self.config, system, messages, tools)
        schema_hash = tools_schema_hash(request["tools"])
        key = recording_key(self.config.model_id, prompt_hash, schema_hash, messages)
        settings = request_settings(request)
        if self.mode is Mode.REPLAY:
            return self.cassette.load(key, request_settings=settings)
        response = self._call_live(request)
        if self.mode is Mode.RECORD:
            self.cassette.save(
                key,
                model_id=self.config.model_id,
                prompt_hash=prompt_hash,
                tools_schema_hash=schema_hash,
                request_settings=settings,
                messages=messages,
                response=response,
            )
        return response

    def _call_live(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.mode is Mode.REPLAY:  # defence in depth; turn() already returned
            raise RuntimeError("REPLAY mode must never call a live model")
        if self._live is None:
            sdk_kwargs = {} if self.max_retries is None else {"max_retries": self.max_retries}
            self._live = _make_live_client(**sdk_kwargs)
        return self._live.messages.create(**request).to_dict()
