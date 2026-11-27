# ADR-0003: Every claim cites a tool call, checked by code
Status: Accepted · Date: 2026-11-27
## Context
A fluent, wrong investigation is more dangerous than an incomplete one.
## Decision
A deterministic grounding checker verifies citations exist, every mentioned ID appears in a cited tool output, and every numeric claim matches its source. Any failure fails the build and is shown to the reviewer.
## Consequences
Packets are more constrained and less fluent. A model-based judge is a soft, secondary metric only.
