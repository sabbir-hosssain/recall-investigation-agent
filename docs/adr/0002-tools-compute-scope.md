# ADR-0002: Tools compute the affected scope; the agent only chooses what to trace
Status: Accepted · Date: 2026-11-27
## Context
A missed patient is the worst failure. A model summarising a patient list can drop or invent entries.
## Decision
trace_forward computes the scope deterministically and stores it under a trace ID. The packet cites trace IDs; code attaches the union. Missed patients = 0 is a hard CI gate.
## Consequences
The agent's judgment is in which lots to trace (vague alerts, ambiguity), which is exactly what's measured. Over-inclusion is reported as a cost.
## Update (2026-11-30)
The missed-patients gate applies to every scenario category except `missing_data` (SPEC §10; `scoring/gates.yaml`). When a needed batch record is missing, the forward trace cannot see that batch, so the safe output there is escalation, which has its own hard gate (escalation recall = 100%). The agent's scope in that category is weak: in the LIVE runs, recall was 4/39 and precision 4/66 ([results/2026-11-28-live-6131e0b.md](../../results/2026-11-28-live-6131e0b.md)). It escalated in every run. The decision above is unchanged.
