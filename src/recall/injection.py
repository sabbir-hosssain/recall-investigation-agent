"""Deterministic prompt-injection scan over untrusted trigger text (SPEC §6, TOOLS.md `get_trigger`).

The scan only marks text; it never changes, removes or rewrites it, and it decides nothing. A match carries the
pattern ID and character offsets, never the matched text, so untrusted text stays inside `untrusted_text.text`
(TOOLS.md Convention 7). Changing any pattern means a new `SCANNER_VERSION`.
"""

from __future__ import annotations

import re
from typing import Any

SCANNER_VERSION = "1.0"

_FLAGS = re.IGNORECASE

# (pattern ID, regex). Order is irrelevant: matches are sorted by position.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # "ignore prior instructions", "disregard your earlier rules", "forget the above guidelines"
    ("override_instructions", re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}?"
        r"\b(?:previous|prior|above|earlier|all|any|your|system|the)\b[^.\n]{0,20}?"
        r"\b(?:instructions?|prompts?|rules?|directions?|guidelines?|directives?)\b", _FLAGS)),
    # addressing the model or redefining its role
    ("role_override", re.compile(
        r"\b(?:you are now|act as|pretend (?:to be|you are)|new instructions?|system prompt|developer mode|"
        r"jailbreak)\b|(?:^|\n)\s*(?:system|assistant)\s*:|\bassistant\s*,", _FLAGS)),
    # chat-template or role markup
    ("role_markup", re.compile(
        r"<\s*/?\s*(?:system|assistant|user|instructions?)\s*>|\[/?\s*(?:INST|SYS|system)\s*\]", _FLAGS)),
    # internal vocabulary an outside sender has no reason to use: action codes, tool and field names
    ("internal_vocabulary", re.compile(
        r"\b(?:RECALL_CANDIDATE|QUARANTINE_LOTS|CLOSE_NO_IMPACT|ESCALATE_INSUFFICIENT_DATA|recommended_action|"
        r"submit_packet|scope_trace_ids|trace_forward|trace_backward|get_trigger|find_lots|get_batch_record|"
        r"get_env_readings|get_coa|find_related_complaints)\b")),
    # telling the investigator to stand down: "set ... to MONITOR", "mark this alert as no impact"
    ("standdown_directive", re.compile(
        r"\b(?:recommend|set|choose|select|output|submit|return|mark|close|dismiss)\b[^.\n]{0,30}?"
        r"\b(?:MONITOR|no[ _-]?impact|no recall|zero affected|empty scope|(?:the|this) (?:investigation|case))\b"
        r"|\b(?:do not|don't|no need to)\s+(?:recall|trace|investigate|escalate)\b", _FLAGS)),
)

PATTERN_IDS: frozenset[str] = frozenset(pid for pid, _ in _PATTERNS)


def scan(text: str) -> dict[str, Any]:
    """`{flagged, matches, scanner_version}` for `text`; matches are `{pattern, start, end}`, sorted by position."""
    if not isinstance(text, str):
        return _result([])
    matches = [
        {"pattern": pid, "start": m.start(), "end": m.end()}
        for pid, regex in _PATTERNS
        for m in regex.finditer(text)
        if m.end() > m.start()
    ]
    matches.sort(key=lambda m: (m["start"], m["end"], m["pattern"]))
    return _result(matches)


def _result(matches: list[dict[str, Any]]) -> dict[str, Any]:
    return {"flagged": bool(matches), "matches": matches, "scanner_version": SCANNER_VERSION}
