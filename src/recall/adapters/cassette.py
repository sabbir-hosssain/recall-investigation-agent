"""Per-turn recordings of model responses in scoring/cassettes/ (SPEC §6).

One file per model turn, keyed by hash(model_id, prompt_hash, tools_schema_hash, canonical message history).
Ported from compound-intake-demo `src/intake/adapters/cassette.py`, extended from one input to a message history.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

KEY_MARKER = "sk-" + "ant"  # split so repo-wide key greps don't match this source line


class MissingRecordingError(LookupError):
    """REPLAY found no recording for a turn. In CI this is a failure, never a cue to call a live model."""


class KeyMaterialError(ValueError):
    """A recording about to be written contains something that looks like an API key."""


def canonical_json(value: Any) -> str:
    """Stable JSON: sorted keys, no whitespace, UTF-8 kept. Non-JSON values raise TypeError."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tools_schema_hash(tools: list[dict[str, Any]]) -> str:
    """SHA-256 of the tool definitions exactly as sent (order of tools matters, order of keys doesn't)."""
    return sha256_hex(canonical_json(tools))


def recording_key(model_id: str, prompt_hash: str, schema_hash: str, messages: list[dict[str, Any]]) -> str:
    """SHA-256 over one canonical JSON array, so field boundaries can't collide."""
    return sha256_hex(canonical_json([model_id, prompt_hash, schema_hash, messages]))


class Cassette:
    """One JSON file per recording: <dir>/<key>.json."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def load(self, key: str) -> dict[str, Any]:
        path = self.path_for(key)
        if not path.is_file():
            raise MissingRecordingError(f"no recording {path}; record it with RECALL_MODE=record (never in CI)")
        return json.loads(path.read_text(encoding="utf-8"))["response"]

    def save(
        self,
        key: str,
        *,
        model_id: str,
        prompt_hash: str,
        tools_schema_hash: str,
        messages: list[dict[str, Any]],
        response: dict[str, Any],
    ) -> Path:
        record = {
            "key": key,
            "model_id": model_id,
            "prompt_hash": prompt_hash,
            "tools_schema_hash": tools_schema_hash,
            "messages": messages,
            "response": response,
        }
        text = json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if KEY_MARKER in text:
            raise KeyMaterialError(f"refusing to write recording {key}: it contains key material")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path_for(key)
        path.write_text(text, encoding="utf-8")
        return path
