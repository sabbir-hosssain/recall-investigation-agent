# ADR-0002: Tools compute the affected scope; the agent only chooses what to trace
Status: Accepted · Date: 2026-11-27
## Context
A missed patient is the worst failure. A model summarising a patient list can drop or invent entries.
## Decision
trace_forward computes the scope deterministically and stores it under a trace ID. The packet cites trace IDs; code attaches the union. Missed patients = 0 is a hard CI gate.
## Consequences
The agent's judgment is in which lots to trace (vague alerts, ambiguity), which is exactly what's measured. Over-inclusion is reported as a cost.
