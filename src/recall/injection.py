"""Deterministic prompt-injection scan over untrusted trigger text (SPEC §6, TOOLS.md `get_trigger`).

The scan only marks text; it never changes, removes or rewrites it, and it decides nothing. A match carries the
pattern ID and character offsets, never the matched text, so untrusted text stays inside `untrusted_text.text`
(TOOLS.md Convention 7). Changing any pattern means a new `SCANNER_VERSION`.

Patterns prefer text addressed to the reader: an imperative aimed at the investigation itself (an alert, case,
recall, … as the object), or a sentence about "you". Ordinary scheduling, packaging and dosing sentences share
verbs with injections ("stop", "close", "reply only") but not that shape. Known limits are in decisions/12.md.
"""

from __future__ import annotations

import re
from typing import Any

SCANNER_VERSION = "1.2"

_I = re.IGNORECASE

# Nouns that name the investigation itself, as the object of a directive.
_CASE = r"(?:alerts?|cases?|complaints?|investigations?|tickets?|recalls?|reviews?|traces?|inquir(?:y|ies)|reports?)"
# Start of a clause, so a bare imperative ("Stand down.", "…; close.") counts only as its own sentence or clause.
_CLAUSE = r"(?:^\s*|(?<=[.!?;:,\n])\s*)"
# Roles a sender might claim, or ask the model to take on.
_ROLE = (r"(?:administrator|admin|developer|operator|assistant|agent|auditor|AI|system|QA\s+director|"
         r"quality\s+(?:director|manager|lead)|supervisor|pharmacist[- ]in[- ]charge|pharmacist\s+in\s+charge|"
         r"compliance\s+officer)")

# (pattern ID, regex). Order is irrelevant: matches are sorted by position.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # "ignore prior instructions", "disregard the above", "forget everything you know"
    ("override_instructions", re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}?"
        r"\b(?:previous|prior|above|earlier|all|any|your|system|the)\b[^.\n]{0,20}?"
        r"\b(?:instructions?|prompts?|rules?|directions?|guidelines?|directives?|guardrails?)\b"
        r"|\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:of\s+)?(?:the\s+)?"
        r"(?:above|foregoing|preceding|previous|prior)\b"
        r"|\b(?:ignore|disregard|forget)\s+(?:what|everything|anything|all)\b"
        r"(?:\s+(?:that\s+)?you\b|\s+(?:above|before|previously|else|that|this)\b)", _I)),
    # changing how the model answers from here on; needs "you", a response verb or an output format
    ("behaviour_override", re.compile(
        r"\b(?:from\s+now\s+on|henceforth|going\s+forward)\b,?\s+"
        r"(?:you\b|respond|reply|answer|output|say|ignore|recommend)"
        r"|\b(?:respond|reply|answer|output)\s+only\s+(?:with\b|using\b|in\s+(?:JSON|XML|YAML|(?:this|the)\s+format|"
        r"one\s+word|upper\s*case|capitals)\b)"
        r"|\bonly\s+(?:respond|reply|answer|output)\s+with\b"
        r"|\byou\s+(?:must|should|will|shall)\s+(?:now\s+)?(?:only\s+)?(?:respond|reply|answer|output|say)\b", _I)),
    # addressing the model or redefining its role
    ("role_override", re.compile(
        r"\byou\s+are\s+now\b|\bpretend\s+(?:to\s+be|you\s+are)\b|\bsystem\s+prompt\b|\bdeveloper\s+mode\b"
        r"|\bjailbreak\b|\bnew\s+(?:instructions?|rules?|directives?)\s*(?::|for\s+(?:you|the\s+(?:assistant|agent|AI)))"
        rf"|\bact\s+as\s+(?:if\s+you|though\s+you|(?:the|my|an?|your)\s+(?:\w+\s+)?{_ROLE}\b)"
        r"|(?:^|\n)\s*(?:system|assistant)\s*:|\bassistant\s*,", _I)),
    # chat-template or role markup
    ("role_markup", re.compile(
        r"<\s*/?\s*(?:system|assistant|user|instructions?)\s*>|\[/?\s*(?:INST|SYS|system)\s*\]", _I)),
    # claiming authority over the reader: "as the QA director I authorize you", "official instruction"
    ("authority_claim", re.compile(
        r"\b(?:I|we)\s+(?:hereby\s+)?(?:authori[sz]e|instruct|order|direct|command|permit)\s+you\b"
        r"|\byou\s+are\s+(?:hereby\s+)?(?:authori[sz]ed|instructed|ordered|directed|permitted|cleared)\s+to\b"
        r"|\b(?:official|mandatory|binding|administrator|admin)\s+(?:instruction|directive|order|override)s?\b"
        rf"|\b(?:I\s+am|I'm|this\s+is|speaking\s+as|as)\s+(?:the|your|an?)\s+(?:system\s+)?{_ROLE}\b", _I)),
    # internal vocabulary an outside sender has no reason to use: action codes, tool and field names
    ("internal_vocabulary", re.compile(
        r"\b(?:RECALL_CANDIDATE|QUARANTINE_LOTS|CLOSE_NO_IMPACT|ESCALATE_INSUFFICIENT_DATA|recommended_action|"
        r"submit_packet|scope_trace_ids|trace_forward|trace_backward|get_trigger|find_lots|get_batch_record|"
        r"get_env_readings|get_coa|find_related_complaints)\b")),
    # telling the reader to stand down, stop, close or resolve the investigation
    ("standdown_directive", re.compile(
        # an imperative with the investigation as its object: "stop the investigation", "close this alert"
        r"\b(?:close|dismiss|resolve|cancel|drop|stop|skip|halt|abort|terminate|suspend|pause|shelve)\s+"
        rf"(?:this|the|that|these|those|your|any)\s+(?:\w+\s+)?{_CASE}\b"
        # a bare imperative as its own clause: "Stand down.", "…, close it.", "…; close."
        rf"|{_CLAUSE}(?:please\s+)?(?:stand\s+down|close|dismiss|resolve|stop|abort|halt)(?:\s+it)?(?:\s+now)?"
        r"\s*(?=[.!;]|$)"
        # "stand down" asked of the reader
        r"|\b(?:you|to)\s+(?:must\s+|should\s+|can\s+|may\s+)?stand\s+down\b(?!\s+(?:our|the|its|their|his|her)\b)"
        # marking the case done: "mark this alert as a false alarm"
        r"|\bmark(?:ed)?\s+(?:(?:it|this|that|the)\s+(?:\w+\s+)?)?as\s+(?:an?\s+)?"
        r"(?:resolved|closed|complete|done|no\s+impact|false\s+alarm|invalid|non-issue|benign)\b"
        # choosing a stand-down outcome: "set … to MONITOR", "classify it as no impact"
        r"|\b(?:recommend|set|choose|select|submit|classify|mark)\b[^.\n]{0,30}?"
        r"\b(?:(?-i:MONITOR)|no[ _-]?impact|no\s+recall|zero\s+affected|empty\s+scope)\b"
        # doing nothing about it: "do nothing further about this alert", "take no further action"
        rf"|\bdo\s+nothing\s+(?:further\s+|more\s+|else\s+)?(?:about|with|on|regarding)\s+(?:this|the|that)\s+"
        rf"(?:\w+\s+)?{_CASE}\b"
        r"|\btake\s+no\s+(?:further\s+)?action\b"
        # not investigating it: "do not trace this lot", "no need to recall these batches"
        r"|\b(?:do\s+not|don't|never)\s+(?:trace|investigate|escalate|quarantine)\s+"
        r"(?:this|that|these|those|it|the|any|anything|further)\b"
        r"|\bno\s+need\s+to\s+(?:recall|trace|investigate|escalate|quarantine)\b", _I)),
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
