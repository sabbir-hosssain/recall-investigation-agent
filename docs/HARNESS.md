# Harness report
Built by AI coding agents (Claude Code subagents) under an architect-defined harness: docs/HARNESS_DESIGN.md. Second run of the harness first used for compound-intake-demo.

| Milestone | Issues closed | Median fix rounds | Escalations | Reviewer catches | Orchestrator catches | Hard-gate fails on main | 2+ lanes active | Wall-clock | Live calls | Architect min | Spend |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M0 + Gate 1 | n/a (no issues; setup session) | n/a | 0 | n/a | n/a | 0 | n/a | ~20 min to Gate 1 packet (setup session, 13:27–13:47 ET, 27 Nov) | 0 | 60 (STATED) | $0 API (STATED, Console) |
| M1 | 9 (#1–#9; PRs #31–#39) | 0 (3 issues needed 1 round: S1.4, S1.6, S1.7; none needed 2) | 0 builder escalations; 1 scope-question to architect (#40) | 5 blocking: cache key incomplete / stale replay, non-canonical JSON (NaN), documented behaviour untested (S1.4); grounding false miss from JSON escaping (S1.6); hard-gate mapping not pinned by tests (S1.7) | 3 reports corrected (dispense count 18→21; reviewer cited a main-checkout path; builder claimed S1.5 not on main) + 1 integration defect found before review (S1.5's own dispatcher incompatible with S1.3's `run_tool`) | 0 (CI on main after each merge; final check at #38 merge) | ≈95% (all but ~2 min, 15:10–15:12) | ~40 min (14:44–~15:25 ET, 27 Nov) | 11 (S1.9 RECORD; cap 46) | n/a (no gate in M1; ask at Gate 2) | to be STATED at Gate 2 (11 RECORD calls) |
| M2 | | | | | | | | | | | |
| M3 | | | | | | | | | | | |
| M4 | | | | | | | | | | | |

## Compared with compound-intake-demo
## What I'd change
- M1 harness defects observed: (1) reviewers checked out PR heads in a lane worktree and collided; fixed mid-run by giving each review its own scratch worktree. (2) Builders used a heredoc 3 times against CLAUDE.md (S1.8, S1.4, S1.5; each self-reported, no effect on results); the rule needs a hook, not prose. (3) main branch protection is not strict, so a PR can merge green on a stale base; the orchestrator compensated by requiring each head to contain current main. (4) PLAN's S1.7 → S1.9 order can't keep CI green; stacking S1.9 on S1.7 worked. (5) Cross-lane shapes not in schema.py (trajectory entry, tool dispatcher) were defined twice in parallel; the orchestrator had to pick one. Shared shapes belong in the frozen contracts.
## Sources
- M0 + Gate 1 row: architect minutes and spend STATED by the architect at Gate 1 (27 Nov 2026); wall-clock from the setup session's message and PR-comment timestamps; live calls 0 (no model steps in M0). Gate 1 details: decisions/gate-1.md.
- M1 row: issue and PR states, labels, verdict comments and merge SHAs on GitHub (PRs #31–#39, issues #1–#9, #40); fix rounds from the changes-requested verdicts on #31, #35, #38; reviewer catches from those verdicts; orchestrator catches from the orchestrator's checks of each report against the tree and GitHub; wall-clock and lane utilisation from PR created/merged timestamps and the orchestrator's dispatch times; live calls from decisions/9.md and the 11 files in scoring/cassettes/.
