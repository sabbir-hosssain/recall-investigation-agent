# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M1 in progress (run started 14:44, 27 Nov)
Active (by lane): data — (no further M1 data issue) · tools S1.2 #2 (PR #34, in review) · agent S1.4 #4 (PR #31, fix round 1) · scoring — (S1.6 waits on S1.2)
Last merges: #33 S1.8 architecture tests · #32 S1.1 mini universe · #28 M0 bootstrap
Blocked (architect): none
Next up: S1.3 and S1.6 (after S1.2) · S1.5 (after S1.4; S1.3 inferred) · S1.7 (after S1.6) · S1.9 (after S1.1, S1.5, S1.7)
Notes:
- For the Gate 2 batch: SPEC §8 gives no `expected_root_cause` vocabulary; S1.1 invented `supplier_nonconformance`, `ingredient_potency`, `no_impact` (decisions/1.md). Not a hard gate.
- Dispense IDs are order-coupled to spec filenames (decisions/1.md); S2.2 must keep file order stable.
- tests/test_architecture.py read-only scan is static and covers tools.py only (decisions/8.md); the runtime store-hash proof belongs to S1.3.
- main branch protection is not strict (PRs can merge on a stale base): the orchestrator requires each PR head to contain current main before merging.
- Reviewers run in their own scratch worktree, never a lane worktree.
