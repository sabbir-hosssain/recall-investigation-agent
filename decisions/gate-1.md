# Decisions — Gate 1 (27 Nov 2026)

| Date | Decision | Why | Reversible |
|---|---|---|---|
| 2026-11-27 | Gate 1 passed. STATED: the architect labelled PR #28 `architect-approved`, completed the Gate 1 actions (repo secrets, local `.redaction-denylist` and `.env`, branch protection, Pages source, API spend limit), and squash-merged #28; throwaway PR #29 closed unmerged. | START_HERE §6.2. | n/a |
| 2026-11-27 | The three defaults raised in the Gate 1 packet stand as merged: `SubmitPacket` in `schema.py`; TOOLS.md Convention 8 (opaque missing records); strict schemas without `pattern`/`format`, optional inputs required-but-nullable. | INFERENCE: approved and merged with no change requested. Now protected; any change goes through `blocked:architect`. | Only via architect-approved PR |
| 2026-11-27 | Harness numbers for M0 + Gate 1 recorded in docs/HARNESS.md: 60 architect minutes and $0 API spend (both STATED). | Project rule: log the numbers the harness can't see at each gate. | Y |
| 2026-11-27 | STATE.md moved to "M1 ready to start" by the setup session, in this PR, before merge. | H4 says only the orchestrator writes STATE.md; the orchestrator hasn't started yet, and leaving "Gate 1 pending" would mislead its first read. | Y |
