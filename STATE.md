# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M1 complete on merge of #38 (S1.7 + stacked S1.9). Next: M2 (Gate 2 at its end). Run 14:44–~15:25 ET, 27 Nov.
Active (by lane): data — · tools — · agent — · scoring —
Last merges: #38 S1.7 scoring harness + #39 S1.9 recordings (stacked) · #37 S1.5 · #35 S1.6 · #36 S1.3 · #31 S1.4 · #34 S1.2 · #33 S1.8 · #32 S1.1
Blocked (architect): #40 scope-question, no hard gate checks recommended_action vs acceptable_actions (options + recommendation in the issue; Gate 2 batch)
Next up (M2): S2.1 (data), S2.3 (tools), S2.5 (scoring); S2.4 (agent) after S2.2 is drafted
M1 summary: 9/9 issues merged; 3 fix rounds (S1.4, S1.6, S1.7), none reached round 2; 0 escalations from builders; 11 live calls (S1.9 RECORD, cap 46). Exit: `make score` runs S-001..S-003 in REPLAY in CI with every hard gate active and passing (escalation/adversarial gates n=0 until M2 adds those categories).
Notes for the Gate 2 batch:
- (a) SPEC §8 gives no `expected_root_cause` vocabulary; S1.1 invented `supplier_nonconformance`, `ingredient_potency`, `no_impact` (decisions/1.md).
- (b) `GROUNDING_FAILED` comes from the S1.6 AC; SPEC §7 lists only SUBMITTED/ESCALATED_BUDGET. (c) Check 3 counts IDs quoted in get_trigger's untrusted_text as grounded (decisions/6.md). (d) Escalation recall also counts `must_escalate` runs outside `missing_data`, stricter than SPEC §10 (decisions/7.md).
- (e) PLAN sequenced S1.7 before S1.9, but S1.7 can't pass CI score-replay without recordings; resolved by stacking S1.9 on S1.7. S2.6/S2.7 have the same shape.
Standing rules: dispense IDs are order-coupled to spec filenames (S2.2 keeps file order) · `tools.run_tool` is the single dispatcher · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · main protection is not strict, so each PR head must contain current main before merge · reviewers use their own scratch worktree.
