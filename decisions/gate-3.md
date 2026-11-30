# Decisions — Gate 3 (29–30 Nov 2026)

Tags: FACT (with source) · STATED (architect) · INFERENCE · UNKNOWN.

| Date | Decision | Why | Reversible |
|---|---|---|---|
| 2026-11-29 | **Gate 3 passed.** STATED: the architect read the Gate 3 packet, README and DEMO.md, ran the pre-publication redaction scan (git history including PR refs, commit metadata, branch names, every issue and PR title, body and comment, milestones, labels, tracked files) with every count 0, tagged `v0.1` and made the repo public. | START_HERE §6; Gate 3 packet (M4 orchestrator report). FACT: `v0.1` points at `35e3457`; the repo is public (GitHub API). | Visibility: Y; tag: Y |
| 2026-11-29 | S4.1 (#24) satisfied by #65's three LIVE runs, as recorded in decisions/24.md. | STATED at M4 start. | n/a |
| 2026-11-29 | Demo 1 links stay on its site root (landing page → "Watch a case run"). | STATED (architect accepted the recommendation). | Y |
| 2026-11-30 | Post-Gate 3: the "How it works" page (#71, PR #72) is accepted. STATED: the architect did the manual checks (phone width 390–500px, reduced motion, dark and light mode, keyboard only) and is happy with them. | The PR's manual check list; no person had checked these before. | Y |
| 2026-11-30 | **Test-split wording corrected in README and on the page.** Both called the test split "held out from prompt tuning" without saying it was not held out from the Gate 2 root-cause changes: S-030 (test) is one of the 4 corrected labels, and the root-cause definitions were added after misses that included S-011 and S-030 (both test). The page now builds the sentence from `overview.json` (`label_corrections.test_split`, read from the specs), and a test pins it. | FACT: `split: test` in `data/scenarios/s011_vague_alert.yaml` and `s030_adversarial.yaml`; the Gate 2 miss list (decisions/gate-2.md, item C, and the Gate 2 packet). Found in the Gate 3 review. | Y |
| 2026-11-30 | Architect minutes and Console spend STATED at Gate 3: M3 ~60 min, $5.21; M4 ~60 min, $9.62; the How it works page ~30 min. Recorded in docs/HARNESS.md. | Project rule: log what the harness can't see. INFERENCE: M4 made no live product calls, so its $9.62 is the coding agents' own usage on the same Console; the figures aren't like-for-like with the $0.64 through Gate 2 (UNKNOWN whether that figure included agent usage). | Y |
