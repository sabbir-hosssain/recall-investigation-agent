# HARNESS DESIGN v2 — how the agents build recall-investigation-agent

> Copied to `docs/HARNESS_DESIGN.md` in M0. Protected after Gate 1.
> Principle: **the gate goes where the irreversibility is.** The harness applies to itself the same rule the product applies to the agent.
> v2 = demo 1's harness plus the lessons recorded in `compound-intake-demo/docs/HARNESS.md` and its DECISIONS-LOG (commit `17abb19`).

## 1. Roles (Claude Code subagents, `.claude/agents/`)
| Role | Does | Never does | Model (start) |
|---|---|---|---|
| **orchestrator** | Picks the next `ready` issue per lane, dispatches roles, verifies reports against GitHub and the tree, merges, writes STATE.md and HARNESS.md, stops at stop conditions | Writes product code; edits protected paths; merges on a report alone | sonnet |
| **builder** | One issue, one branch, one worktree; tests first; PR with the AC checklist and attempt log in the PR body | Comments on or edits issues; touches files outside the list without saying why; weakens tests; edits protected paths | default (strongest available) |
| **reviewer** | Fresh context; runs the checks in the PR's own worktree; checks AC, invariants, test integrity, scope; verdict as label + comment quoting the head SHA and test count | Writes code; reviews on `main` instead of the PR head | sonnet |
| **data-author** | Scenario specs, generator, universe, fixtures, and data-validation tests under `tests/data/` only | Writes product code; reads `src/recall/` to fit labels to behaviour | sonnet |

Builders take the `tools`, `agent` and `scoring` lanes; the data-author takes `data`.

## 2. The loop
```
orchestrator: read STATE.md → for each lane with no active issue:
  pick the lowest-numbered ready issue with hard dependencies closed (inferred ones may be open)
  → label in-progress → dispatch (issue number + body + "read CLAUDE.md") in the lane's worktree
  → PR opened → CI → reviewer (PR number + optional "check also" list)
  → changes requested? → same role, fix round += 1 (max 2) → else blocked:architect with options
  → MERGE CHECK (all on GitHub, not from reports):
       CI green on the head SHA · label reviewer-approved · a verdict comment quoting that SHA and a test count
       · inferred dependencies merged and the affected AC re-checked
       · the PR head contains current main (protection isn't strict; stale bases are caught here)
  → orchestrator rewrites STATE.md on the PR branch → gh pr merge --auto --squash → close the issue explicitly
  → record metrics → next
```
- **Carrier for model-input changes:** a story that changes what the model sees (universe data, a tool output or description, the live prompt) invalidates every recording key. Such stories merge, after review, into a milestone carrier branch; approval in the carrier meets hard dependencies; the carrier merges to `main` together with its re-recording, so `main` stays green. (Added at Gate 2.)
- **Verify reports by rule.** Any ID, count or case an agent cites in a report is checked against the file or GitHub before it goes into STATE.md, a packet or HARNESS.md.
- **Parallelism:** up to 4 active issues (one per lane), each in `.claude/worktrees/<lane>`; each review in its own scratch worktree `.claude/worktrees/review-<N>`. Data-lane and code-lane files don't overlap by design; the shared contracts (`schema.py`, `docs/TOOLS.md`) are protected.
- **Stop-and-ask inside a lane:** a builder that finds its AC conflicts with another rule stops, lists the knock-on effects and changes nothing; the orchestrator decides or escalates.

## 3. GitHub labels
`ready` · `in-progress` · `needs-review` · `reviewer-approved` · `changes-requested` · `blocked:architect` · `scope-question` · `architect-approved` (architect only) · `lane:data` · `lane:tools` · `lane:agent` · `lane:scoring` · `M1` … `M4`

## 4. Stop conditions
1. The milestone's exit criteria pass on `main`.
2. A gate is reached (M0, M2, M4).
3. The run cap is reached (start: ~150 turns or 3 hours per milestone run).
4. Every remaining issue in the milestone is blocked.
5. A hard-gate failure on `main`: fixing `main` comes first.

## 5. Gates
**Deterministic:**
| Gate | Mechanism |
|---|---|
| Single commands | Hook `.claude/hooks/block_heredoc.py` blocks Bash commands containing a heredoc (`<<WORD`); use the Write tool or `--body-file` instead (added after M1: prose alone didn't stop heredocs) |
| Protected paths | Hook `.claude/hooks/protect_paths.py` blocks Edit/Write on `.claude/protected-paths.txt` globs. The separate workflow `protected-paths.yml` fails PRs touching them unless labelled `architect-approved` |
| Locked scenarios | After Gate 2, `data/scenarios/LOCKED` exists; the hook and CI then protect `data/scenarios/**`, `data/universe/**` and `data/generator/**` |
| Redaction | `scripts/redaction_check.py` (whole-word, fail-closed in CI) with the `REDACTION_DENYLIST` secret, or the local gitignored `.redaction-denylist` |
| Product invariants | Architecture test, read-only proof, grounding checker, hard scoring gates (SPEC §10) |
| Context | SessionStart hook re-injects CLAUDE.md's invariants and STATE.md on startup, resume, clear and compact |

**Protected paths:** `CLAUDE.md`, `docs/SPEC.md`, `docs/HARNESS_DESIGN.md`, `docs/TOOLS.md`, `docs/adr/*`, `src/recall/schema.py`, `scoring/gates.yaml`, `.claude/settings.json`, `.claude/hooks/*`, `.claude/agents/*`, `.claude/protected-paths.txt`, `.github/workflows/*`, `scripts/redaction_check.py`, `scripts/protected_paths_check.py`, plus the locked data after Gate 2.

**Human:** Gate 1, Gate 2, Gate 3, and `blocked:architect` items, batched at gates unless every lane is stopped.

## 6. Context engineering rules
1. No agent relies on chat history. Each starts with CLAUDE.md + its role brief + one issue. Handoffs go through PRs, issue comments (orchestrator only), STATE.md and `decisions/`.
2. CLAUDE.md stays under ~60 lines; detail lives in `docs/` and is read on demand.
3. STATE.md is one screen, rewritten (never appended) by the orchestrator only, on the PR branch before merge.
4. Each issue lists its expected files, always including `decisions/<n>.md` and the test file.
5. ADRs are final (written in M0); agents cite them and never re-argue them. No issue's only files are protected.
6. After a compaction, the SessionStart hook re-injects the invariants and STATE.md.
7. Decisions: one file per issue, `decisions/<n>.md`: `date | decision | why | reversible`. No shared log.
8. Briefs ask for plain single commands: no chained commands, heredocs or wrapper scripts. A blocked command is reported, never worked around.
9. Issues cite only files on `main`.

## 7. Definition of done (per issue)
AC checked in the PR · tests added and passing · CI green on the head SHA · reviewer verdict on GitHub (label + comment with SHA and test count) · decisions recorded · STATE.md rewritten by the orchestrator at merge.

## 8. Harness metrics (`docs/HARNESS.md`, per milestone)
Issues closed · median fix rounds · escalations · reviewer catches by category · orchestrator catches (reports corrected) · hard-gate failures on `main` · parallel-lane utilisation (time with 2+ lanes active) · wall-clock · live model calls · architect minutes and spend (asked for and logged at each gate). Final row: comparison with demo 1.

## 9. Failure playbook
| Symptom | Response |
|---|---|
| Builder loops | Stop after 2 fix rounds; escalate with a diagnosis |
| A test passes only after weakening | Reviewer rejects; repeat offences logged as a harness defect |
| A scoring gate regresses | Fix code or prompt (a new prompt version file); never labels or gates |
| A report doesn't match GitHub or the tree | Orchestrator re-derives; logs an orchestrator catch |
| Merge conflict between lanes | The later PR rebases; check whether the file split needs fixing |
| Scope pressure | `scope-question` issue; continue with the in-scope minimum |
| A live step needs the key | Use the H10 prefix only; if the key is missing or short (checked by length, never by value), `blocked:architect` |
| A command is blocked by the environment | Report it in the PR; never wrap or work around it |
