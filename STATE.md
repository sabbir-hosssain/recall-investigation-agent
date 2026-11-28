# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: Gate 2 passed (27 Nov). M3 ready to start. Scenarios, universe and generator LOCKED (`data/scenarios/LOCKED`).
Active (by lane): data — · tools — · agent — · scoring —
Last merges to main: #57 Gate 2 decisions + full re-record (127 recordings, prompt v3, all gates pass) · #54 Gate 2 packet · #53 M2 carrier
Blocked (architect): none open.
In scope for the M3 run besides PLAN M3: #17 S2.8 variance (3 LIVE runs over all 30; recordings unchanged), #55 zero-use test (tests/data/ only), #56 pricing table. #18 judge cut.
Reference run: results/2026-11-28-record-c96202b.md (REPLAY of the committed recordings; CI reproduces it).
Gate 2 changes to know (decisions/gate-2.md): root-cause rule = SPEC §8 (pharmacy evidence; assay range 95.0–105.0%, fictional) and the model sees it in the `root_cause` description; 4 labels corrected (S-001, S-030, S-005, S-010) and disclosed for the README; baseline is "strengthened" vs SPEC §9 (README must say so); carrier pattern in HARNESS_DESIGN §2; universe is 120 lots / 139 batches / 454 dispenses / 292 patients.
Standing rules: dispense IDs are order-coupled to spec filenames · `tools.run_tool` is the single dispatcher · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · each PR head must contain current main (or current carrier) before merge · reviewers use their own scratch worktree · never read `.env`, even by length.
