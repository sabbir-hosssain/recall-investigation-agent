# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M3 in progress (orchestrator run started 27 Nov 22:08 EST). Scenarios, universe and generator LOCKED (`data/scenarios/LOCKED`).
Active (by lane): data — (no ready data issue left in scope) · tools #19 S3.1 (PR #60, merging main in) · agent #17 S2.8 variance (LIVE runs) · scoring #21 S3.3
Last merges to main: #61 S2.11 zero-use re-pinned for S-003, S-021 (lot in no batch) and S-022 (batch never dispensed) · #59 S3.5 showcase fixtures (part of #23) · #57 Gate 2 decisions + full re-record
Open carry-over: #23 stays open until #20 (S3.2) lands and `make demo` matches the fixtures in `data/demo/` (S-008 vague alert, S-002 complaint→lot, S-017 red herring, S-029 injection).
Blocked (architect): none open.
In scope for the M3 run besides PLAN M3: #17 S2.8 variance (3 LIVE runs over all 30, ≤400 calls; recordings unchanged), #56 pricing table. #55 done. #18 judge cut.
M3 exit: a fresh clone with no API key runs `make demo`; the Pages site is live (Pages already enabled, workflow build, deploys on `viewer/**` pushes to main).
Reference run: results/2026-11-28-record-c96202b.md (REPLAY of the committed recordings; CI reproduces it).
Gate 2 changes to know (decisions/gate-2.md): root-cause rule = SPEC §8 (pharmacy evidence; assay range 95.0–105.0%, fictional); 4 labels corrected (S-001, S-030, S-005, S-010) and disclosed wherever results are shown; baseline is "strengthened" vs SPEC §9; carrier pattern in HARNESS_DESIGN §2; universe is 120 lots / 139 batches / 454 dispenses / 292 patients.
Standing rules: dispense IDs are order-coupled to spec filenames · `tools.run_tool` is the single dispatcher · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · each PR head must contain current main (or current carrier) before merge · reviewers use their own scratch worktree · never read `.env`, even by length.
