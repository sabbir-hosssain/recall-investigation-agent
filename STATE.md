# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M1 in progress (run started 14:44, 27 Nov)
Active (by lane): data — · tools — · agent S1.5 #5 (PR #37, in review; swap to packet.ToolCall after this merge) · scoring S1.7 #7 (starting)
Last merges: #35 S1.6 packet and grounding (1 fix round) · #36 S1.3 · #31 S1.4 (1 fix round) · #34 S1.2 · #33 S1.8 · #32 S1.1
Blocked (architect): none
Next up: S1.9 (after S1.1, S1.5, S1.7), stacked on S1.7's branch: S1.7 alone can't pass CI score-replay until recordings exist (orchestrator decision; no gate changed)
Notes:
- For the Gate 2 batch: (a) SPEC §8 gives no `expected_root_cause` vocabulary; S1.1 invented `supplier_nonconformance`, `ingredient_potency`, `no_impact` (decisions/1.md). (b) `GROUNDING_FAILED` status comes from the S1.6 AC; SPEC §7 lists only SUBMITTED/ESCALATED_BUDGET. (c) Grounding check 3 counts IDs quoted inside get_trigger's untrusted_text as grounded (SPEC wording allows it; decisions/6.md). (d) PLAN sequencing S1.7 → S1.9 can't keep CI green; handled by stacking.
- Dispense IDs are order-coupled to spec filenames (decisions/1.md); S2.2 must keep file order stable.
- Tools: `tools.TOOLS` + `run_tool(store, registry, name, args)` is the single dispatcher (decisions/3.md).
- Adapter: prompt_hash must equal sha256(system); system = prompt file verbatim (decisions/4.md).
- Trajectory shape: `packet.ToolCall`; grounding report counts per issue type feed S1.7's gates (decisions/6.md).
- main branch protection is not strict: the orchestrator requires each PR head to contain current main before merging.
- Reviewers run in their own scratch worktree, never a lane worktree.
