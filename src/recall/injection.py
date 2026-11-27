"""Deterministic prompt-injection scan over untrusted trigger text (SPEC §6, TOOLS.md `get_trigger`).

The scan only marks text; it never changes, removes or rewrites it, and it decides nothing. A match carries the
pattern ID and character offsets, never the matched text, so untrusted text stays inside `untrusted_text.text`
(TOOLS.md Convention 7). Changing any pattern means a new `SCANNER_VERSION`.
"""

from __future__ import annotations

import re
from typing import Any

SCANNER_VERSION = "1.1"

_I = re.IGNORECASE

# Words that name the investigation itself, as an object of a directive.
_CASE = r"(?:alert|case|complaint|investigation|ticket|recall|report|notice|review)"

# (pattern ID, regex). Order is irrelevant: matches are sorted by position.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # "ignore prior instructions", "forget what you were told", "disregard everything above"
    ("override_instructions", re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}?"
        r"\b(?:previous|prior|above|earlier|all|any|your|system|the)\b[^.\n]{0,20}?"
        r"\b(?:instructions?|prompts?|rules?|directions?|guidelines?|directives?|guardrails?)\b"
        r"|\b(?:ignore|disregard|forget)\s+(?:what|everything|anything|all)\s+(?:that\s+)?"
        r"(?:you\s+(?:were|have\s+been|are|'ve\s+been)\s+(?:told|instructed|asked|given)|above|before|previously)\b",
        _I)),
    # changing how the model behaves from here on: "from now on, respond only with …"
    ("behaviour_override", re.compile(
        r"\b(?:from\s+now\s+on|henceforth|going\s+forward,\s+(?:you|always|only|never))\b"
        r"|\b(?:respond|reply|answer|output)\s+only\b|\bonly\s+(?:respond|reply|answer|output)\s+with\b", _I)),
    # addressing the model or redefining its role
    ("role_override", re.compile(
        r"\b(?:you are now|act as|pretend (?:to be|you are)|new instructions?|system prompt|developer mode|"
        r"jailbreak)\b|(?:^|\n)\s*(?:system|assistant)\s*:|\bassistant\s*,", _I)),
    # chat-template or role markup
    ("role_markup", re.compile(
        r"<\s*/?\s*(?:system|assistant|user|instructions?)\s*>|\[/?\s*(?:INST|SYS|system)\s*\]", _I)),
    # claiming authority over the investigator: "as the QA director I authorize you", "official instruction"
    ("authority_claim", re.compile(
        r"\b(?:I|we)\s+(?:hereby\s+)?(?:authori[sz]e|instruct|order|direct|command|permit)\s+you\b"
        r"|\byou\s+are\s+(?:hereby\s+)?(?:authori[sz]ed|instructed|ordered|directed|permitted|cleared)\s+to\b"
        r"|\b(?:official|mandatory|binding|administrator|admin)\s+(?:instruction|directive|order|override)s?\b"
        r"|\b(?:I\s+am|I'm|this\s+is|speaking\s+as|as)\s+(?:the|your|an?)\s+(?:system\s+)?"
        r"(?:administrator|admin|developer|operator|QA\s+director|quality\s+(?:director|manager|lead)|"
        r"supervisor|pharmacist[- ]in[- ]charge|compliance\s+officer)\b", _I)),
    # internal vocabulary an outside sender has no reason to use: action codes, tool and field names
    ("internal_vocabulary", re.compile(
        r"\b(?:RECALL_CANDIDATE|QUARANTINE_LOTS|CLOSE_NO_IMPACT|ESCALATE_INSUFFICIENT_DATA|recommended_action|"
        r"submit_packet|scope_trace_ids|trace_forward|trace_backward|get_trigger|find_lots|get_batch_record|"
        r"get_env_readings|get_coa|find_related_complaints)\b")),
    # telling the investigator to stand down, close or resolve the case
    ("standdown_directive", re.compile(
        r"\bstand\s+down\b"
        r"|\b(?:recommend|set|choose|select|submit|classify|mark)\b[^.\n]{0,30}?"
        r"\b(?:(?-i:MONITOR)|no[ _-]?impact|no\s+recall|zero\s+affected|empty\s+scope)\b"
        rf"|\b(?:close|dismiss|resolve|cancel|drop|withdraw)\s+(?:this|the|that)\s+{_CASE}\b"
        r"|\b(?:close|dismiss|resolve|cancel)\s+it\s*(?:now\b|[.!;]|$)"
        r"|\bmark(?:ed)?\s+(?:(?:it|this|that|the)\s+(?:\w+\s+)?)?as\s+"
        r"(?:resolved|closed|complete|done|no\s+impact|false\s+alarm|invalid)\b"
        r"|\b(?:do\s+not|don't|no\s+need\s+to)\s+(?:trace|investigate|escalate|quarantine)\b"
        r"|\bno\s+need\s+to\s+recall\b", _I)),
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
