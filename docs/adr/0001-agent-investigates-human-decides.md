# ADR-0001: The agent investigates; a human decides
Status: Accepted · Date: 2026-11-27
## Context
A recall, a quarantine or a patient notification is costly and hard to undo. An investigation is cheap to redo.
## Decision
The agent has read-only tools and one output, a packet. Only a human Decision is committed, to an append-only audit chain. Notifications, recall execution and recall classification are out of scope.
## Consequences
The benefit is faster, better-evidenced investigations, not automation. Every packet costs reviewer time.
