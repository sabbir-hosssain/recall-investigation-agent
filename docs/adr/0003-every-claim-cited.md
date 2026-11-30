# ADR-0003: Every claim cites a tool call, checked by code
Status: Accepted · Date: 2026-11-27
## Context
A fluent, wrong investigation is more dangerous than an incomplete one.
## Decision
A deterministic grounding checker verifies citations exist, every mentioned ID appears in a cited tool output, and every numeric claim matches its source. Any failure fails the build and is shown to the reviewer.
## Consequences
Packets are more constrained and less fluent. A model-based judge is a soft, secondary metric only.
## Update (2026-11-30)
- **No judge was built.** The LLM judge (S2.9) was cut at Gate 2, first in the plan's cut order ([decisions/gate-2.md](../../decisions/gate-2.md), item H). Packet quality is measured only by the deterministic checks and the scenario labels.
- **IDs in untrusted text are not evidence.** When the checker collects the IDs that a cited tool output supports, it skips every `untrusted_text` field, which holds the alert or complaint text written by whoever sent it. A packet that repeats an ID found only there gets `UNKNOWN_ID` and fails the gate. Structured trigger fields from the store (for example `lot_ids`) still count ([decisions/41.md](../../decisions/41.md)). The injection scan reports match positions, never the matched text, so it cannot carry such IDs into another field ([decisions/12.md](../../decisions/12.md)).

The decision above is unchanged.
