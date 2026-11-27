# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M2 exit criteria pass on main with the merge of carrier #53. **Gate 2 reached: stopped.** Run 17:47–~18:45 ET, 27 Nov. Gate 2 packet: docs/gate-2-packet.md (PR "Gate 2 review packet").
Active (by lane): data — · tools — · agent — · scoring —
Last merges to main: #53 M2 carrier (S2.1 #45, S2.2 #50, S2.3 #46, S2.4 #47, S2.6 #51, S2.7 #52) · #49 #41 · #48 S2.5 · #44 · #43
Blocked (architect): none open. Gate 2 decisions are listed in the packet.
Not started (M2): S2.8 variance (#17, cuttable; ~3 × 128 LIVE calls) and S2.9 judge (#18, stretch). Left for the architect's call at Gate 2.
M2 summary: 8 issues closed (#10–#16, #41); fix rounds: S2.3 needed 2, all others 0; 0 blocked:architect; 1 builder stop on a hard-gate failure (S2.7, v2 pass), resolved by prompt v3 inside the issue's cap; live calls 253 of 370 (125 v2 + 128 v3). Exit: REPLAY of 128 committed recordings passes every hard gate on all/dev/test; escalation n=2 dev / 1 test, adversarial n=1 / 1.
Notes for the Gate 2 batch (details in the packet):
- (f) `m2-stack` carrier: replay-breaking stories merged there after review, landed on main together with S2.7's recordings; approved-in-carrier counted as meeting hard deps; main stayed green.
- (g) S2.5 baseline deviates from SPEC §9 (missing record first; "nothing traceable → escalate"), flattering it vs the literal SPEC.
- (h) docs/TOOLS.md (protected) still shows `"scanner_version": "none"`.
- (i) Universe: 301 dispenses in S2.1; after S2.2, 120 lots / 87 batches / 454 dispenses / 292 patients; #10's ±25% ceiling dropped for a floor + exact composition check.
- (j) Prompt v3 tuned on two dev failures (S-019, S-023 MONITOR); test split passed under v2 too. One sample per scenario.
- (k) All 5 root-cause misses are supplier-alert cases split between `supplier_nonconformance` and an `ingredient_*` code (vocabulary boundary).
Standing rules: dispense IDs are order-coupled to spec filenames · `tools.run_tool` is the single dispatcher · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · each PR head must contain current main (or current carrier) before merge · reviewers use their own scratch worktree · never read `.env`, even by length.
