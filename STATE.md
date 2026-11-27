# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M2 in progress (Gate 2 at its end). Run started 17:47 ET, 27 Nov.
Active (by lane): data #11 S2.2 · tools #12 S2.3 (fix round 2, PR #46) · agent #13 S2.4 (approved PR #47, merge waits on S2.2) · scoring — (S2.6 waits for S2.2 in the stack)
Carrier branch `m2-stack`: stories that change model input (universe, get_trigger output, prompt) can't replay the M1 recordings, so they merge there after review; S2.7 re-records on top and the carrier merges to main as one PR when fully green. In stack: #45 S2.1. Queued for stack: #47 S2.4, #46 S2.3, S2.2, S2.6 (+ S2.7 stacked on it).
Last merges to main: #49 #41 untrusted-text IDs not grounding · #48 S2.5 baseline · #44 (#42) · #43 (#40) · #38 S1.7 + #39 S1.9
Blocked (architect): none open
Next up: S2.6 on m2-stack once S2.2 is in the stack → S2.7 stacked on S2.6
Notes for the Gate 2 batch:
- (f) Stacking: approved stories merged into `m2-stack` count as satisfying hard deps for stories branched from it; their issues close when the carrier merges. Intermediate stack PRs are red only on MissingRecordingError (verified per PR); main stays green.
- (g) S2.5 baseline deviates from SPEC §9's literal rules: missing record checked before "no dispenses", plus an added rule "nothing traceable → escalate". Both make the baseline safer/stronger than the literal reading (decisions/14.md); the agent-vs-baseline table must say so.
- (h) docs/TOOLS.md (protected) still shows `"scanner_version": "none"` in the get_trigger example; S2.3 changes it.
- (i) S2.1 universe has 301 dispenses (PR body and decisions/10.md say 300); within ±25%.
Standing rules: dispense IDs are order-coupled to spec filenames · `tools.run_tool` is the single dispatcher · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · each PR head must contain current main (or current `m2-stack` for stacked PRs) before merge · reviewers use their own scratch worktree.
