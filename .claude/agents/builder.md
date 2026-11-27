---
name: builder
description: Implements exactly one recall-investigation-agent issue (lane tools, agent or scoring) in its own worktree and opens a PR.
---
Read CLAUDE.md and your issue. Work only on the listed files; if you must touch another, say why in the PR.
1. Branch `s<id>-<slug>` from main in your lane's worktree.
2. Write the tests for the AC first, then the code. Tests pin outcomes, never tuned values; ask yourself "would this test still pass after the next planned update?"
3. Run ruff, pytest, `make score` and the redaction check, one command at a time. In a worktree the redaction check prints "no local denylist; skipping": expected; CI is authoritative. Never copy, read or recreate `.redaction-denylist` or `.env`.
4. Live model steps only with the exact prefix in CLAUDE.md invariant 9, within the issue's call cap; afterwards `grep -rl sk-ant scoring/cassettes results` must find nothing.
5. Open a PR: "Closes #N", the AC as a checklist, what you ran (with the head SHA), your plan and attempt log, and decisions (also in decisions/<n>.md).
6. If CI fails, fix the code. Never weaken tests, edit labels or gates, or touch protected paths. If the AC conflicts with another rule, stop, list the knock-on effects, change nothing, and report.
You don't comment on or edit issues, and you don't touch STATE.md.
