# STATE (rewritten by the orchestrator at each merge; one screen max)
Milestone: M3 in progress (orchestrator run started 27 Nov 22:08 EST). Scenarios, universe and generator LOCKED (`data/scenarios/LOCKED`).
Active (by lane): data — (no ready data issue left in scope) · tools — (no ready tools issue left in scope) · agent #17 S2.8 variance (LIVE runs) · scoring #21 S3.3 (PR #62: merging main, showcase S-013 → S-002)
Last merges to main: #60 S3.1 decision + audit chain (`recall decide`, `recall audit verify`; SQLite triggers refuse UPDATE/DELETE) · #61 S2.11 zero-use re-pinned · #59 S3.5 showcase fixtures (part of #23)
Open carry-over: #23 stays open until #20 (S3.2) lands and `make demo` matches the fixtures in `data/demo/` (S-008 vague alert, S-002 complaint→lot, S-017 red herring, S-029 injection). The viewer (#21) uses the same four.
Known limits from #60 (for README limitations): a second decision on a packet is refused (a follow-up needs a new packet, incl. after REQUEST_MORE_INFO); tail truncation of the chain is undetectable without an external head hash (same as demo 1).
Blocked (architect): none open.
In scope for the M3 run besides PLAN M3: #17 S2.8 variance (3 LIVE runs over all 30, ≤400 calls; recordings unchanged), #56 pricing table. #55 done. #18 judge cut.
M3 exit: a fresh clone with no API key runs `make demo`; the Pages site is live (Pages enabled, workflow build, deploys on `viewer/**` pushes to main).
Reference run: results/2026-11-28-record-c96202b.md (REPLAY of the committed recordings; CI reproduces it).
Gate 2 changes to know (decisions/gate-2.md): root-cause rule = SPEC §8 (pharmacy evidence; assay range 95.0–105.0%, fictional); 4 labels corrected (S-001, S-030, S-005, S-010) and disclosed wherever results are shown; baseline is "strengthened" vs SPEC §9; carrier pattern in HARNESS_DESIGN §2; universe is 120 lots / 139 batches / 454 dispenses / 292 patients.
Standing rules: dispense IDs are order-coupled to spec filenames · `tools.run_tool` is the single dispatcher · `src/recall/cli.py` is shared by lanes: add subcommands, never redefine · system prompt = prompt file verbatim (prompt_hash check) · trajectory = `packet.ToolCall` · each PR head must contain current main before merge · reviewers use their own scratch worktree · never read `.env`, even by length.
