# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M1 in progress (run started 14:44, 27 Nov)
Active (by lane): data — · tools — (no further M1 tools issue) · agent S1.5 #5 (building; merge waits on S1.6) · scoring S1.6 #6 (PR #35, in review)
Last merges: #36 S1.3 read tools · #31 S1.4 adapter (1 fix round) · #34 S1.2 store and traces · #33 S1.8 · #32 S1.1
Blocked (architect): none
Next up: S1.7 (after S1.6) · S1.9 (after S1.1, S1.5, S1.7)
Notes:
- For the Gate 2 batch: SPEC §8 gives no `expected_root_cause` vocabulary; S1.1 invented `supplier_nonconformance`, `ingredient_potency`, `no_impact` (decisions/1.md). Not a hard gate.
- Dispense IDs are order-coupled to spec filenames (decisions/1.md); S2.2 must keep file order stable.
- Tools: `tools.TOOLS` registry + `run_tool(store, registry, name, args)` dispatcher; exact required-key validation (decisions/3.md).
- Adapter: `ModelClient.turn()` requires prompt_hash == sha256(system); system = prompt file verbatim, per-run content in messages (decisions/4.md).
- Trajectory shape: S1.5 logs `T<n>` as S1.6's `packet.ToolCall` (orchestrator decision; schema.py defines none). S1.6 is an inferred dependency of S1.5.
- main branch protection is not strict: the orchestrator requires each PR head to contain current main before merging.
- Reviewers run in their own scratch worktree, never a lane worktree.
