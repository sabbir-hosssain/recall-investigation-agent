# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M1 in progress (run started 14:44, 27 Nov)
Active (by lane): data — (no further M1 data issue) · tools S1.3 #3 (building) · agent S1.5 #5 (starting; S1.3 inferred, merge waits) · scoring S1.6 #6 (building)
Last merges: #31 S1.4 adapter (1 fix round) · #34 S1.2 store and traces · #33 S1.8 architecture tests · #32 S1.1 mini universe
Blocked (architect): none
Next up: S1.7 (after S1.6) · S1.9 (after S1.1, S1.5, S1.7)
Notes:
- For the Gate 2 batch: SPEC §8 gives no `expected_root_cause` vocabulary; S1.1 invented `supplier_nonconformance`, `ingredient_potency`, `no_impact` (decisions/1.md). Not a hard gate.
- Dispense IDs are order-coupled to spec filenames (decisions/1.md); S2.2 must keep file order stable.
- Adapter: `ModelClient.turn()` requires prompt_hash == sha256(system); system must be the prompt file verbatim, per-run content goes in messages (decisions/4.md).
- Read-only: store is `PRAGMA query_only` after load; `Store.digest()` for S1.3's proof (decisions/2.md). Architecture scan is static, tools.py only (decisions/8.md).
- main branch protection is not strict: the orchestrator requires each PR head to contain current main before merging.
- Reviewers run in their own scratch worktree, never a lane worktree.
