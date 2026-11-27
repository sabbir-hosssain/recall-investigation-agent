# Gate 1 review packet: M0 bootstrap

PR #28 (`m0-bootstrap`) · Fri 27 Nov 2026 · Reading time: ~20 min.
Tags: FACT (with source) · STATED · INFERENCE · UNKNOWN.

## 1. Where it stands
M0 is built and waiting on you. The repo is private (FACT: GitHub API, `private: true`). Nothing is merged. No `blocked:architect` issues are open. Three small decisions need your confirmation (§5); each has a default I'd keep.

## 2. What was done
- **Harness copied** from compound-intake-demo@17abb19 with the pack's adaptations: hook and CI check now lock `data/scenarios`, `data/universe` and `data/generator` when `data/scenarios/LOCKED` exists; PR template points at `decisions/<n>.md`. Unchanged copies are byte-identical (FACT: `cmp` against the demo 1 checkout).
- **New files** from bootstrap pack B: CLAUDE.md (32 lines), settings, 4 agent briefs, 3 new workflows, config, gates, Makefile, STATE.md, decisions, HARNESS.md, PROJECT_BRIEF.md, ADR-0001..0005, README skeleton, `pyproject.toml`.
- **Docs** copied verbatim: `docs/SPEC.md`, `docs/PLAN.md`, `docs/HARNESS_DESIGN.md`.
- **Frozen contracts:** `src/recall/schema.py` (10 entities + `SubmitPacket`) and `docs/TOOLS.md` (8 tools + `submit_packet`; each with a strict input schema, example input and example output). `tests/test_tools_contract.py` parses TOOLS.md, so the doc can't drift from the schema silently.
- **Data:** SHF-001..015 and `ingredient_master.yaml` from demo 1.
- **GitHub:** 16 labels, milestones M1–M4, issues #1–#27 (one per PLAN story, S1.1–S4.4) (FACT: REST API responses).
- **Hook and settings syntax** checked against the current Claude Code docs (FACT: code.claude.com/docs/en/hooks, /settings, /sub-agents, /tools-reference). Details in `decisions/M0.md`.

## 3. M0 exit criteria
| Criterion (PLAN M0) | Status | Evidence |
|---|---|---|
| CI green on the skeleton | **Partly, as expected.** `lint`, `test`, `score-replay` pass. `redaction` fails closed (no secret yet). `protected-paths` fails until you label the PR | FACT: check runs on head `123f197`; CI test job "134 passed"; redaction log "no denylist available in CI; failing closed" |
| Hook blocks a protected-path edit | Done | FACT: `test_hook_blocks_protected_paths` (9 paths, exit 2, message names `blocked:architect`); allow cases and the LOCKED rule tested too |
| Protected-paths workflow fails on a planted change in a throwaway branch | Done | FACT: draft PR #29 adds one line to `docs/SPEC.md`; its `protected-paths` job failed listing exactly `docs/SPEC.md`. Close it after Gate 1 |
| All issues exist | Done | FACT: #1–#27, each with `ready`, a lane label, an `M<n>` label and a milestone |
| STATE.md initialised | Done | Pack B.15 text |
| `docs/PROJECT_BRIEF.md` committed | Done | Public-safe; no mention of the conversation |
| Gate 1 packet posted | This file, also as a PR comment | |

## 4. Deviations from the bootstrap pack
All small and recorded in `decisions/M0.md`:
1. SessionStart matcher adds `fork` (the docs now list it). `MultiEdit` stays in the PreToolUse matcher although it's no longer a listed tool (harmless).
2. Makefile: `.PHONY` added; `make score` prints a placeholder until S1.7, like the CI job.
3. `data/formulas/README.md` rewritten (demo 1's described rules that don't exist here).
4. No `viewer/` placeholder: it would trigger a Pages deploy at merge, before Pages is enabled.
5. Added `pyproject.toml`, `uv.lock`, `src/recall/__init__.py` and 4 test files (E0.2/E0.3).

## 5. Decisions I need (confirm or change; defaults are already in the PR)
1. **`SubmitPacket` lives in the protected `schema.py`.** The pack says schema.py is "from SPEC §4"; I also put the SPEC §7 `submit_packet` input there, because the agent lane (S1.5) and scoring lane (S1.6) both depend on it. *Recommendation: keep.* Alternative: S1.6 defines it in `packet.py` (unprotected, two lanes can drift).
2. **Missing batch records are opaque to every tool** (TOOLS.md Convention 8): no lots, operator, room or equipment, and `trace_forward` can't reach the batch from a lot. INFERENCE from SPEC §8/§10: this is what makes `missing_data` an escalation case, and it is why that category is exempt from the missed-patients gate. *Recommendation: keep.*
3. **Strict tool schemas avoid `pattern`/`format`/length keywords**; optional inputs are required-but-nullable. FACT: that pattern worked with the pinned model in demo 1 (demo 1 DECISIONS-LOG, issue #5). UNKNOWN: whether strict mode accepts those keywords today. I couldn't open the limits page in this session (the fetch needed an approval nobody was there to give). S1.5 carries a "check also" to confirm. *Recommendation: keep; tools validate formats themselves.*

Also fixed where SPEC was silent (INFERENCE, in `decisions/M0.md`): `RM-<site number>-<n>`, `EQ-###`, `ENV-#####`, `RX-#####`, two-letter state codes, timestamps with offsets, `numeric_claims[].value` as a number, `trace_forward` counts by batch site and dispense channel.

## 6. Your Gate 1 actions (START_HERE §6.2)
1. Read this; label PR #28 `architect-approved` (re-runs `protected-paths`).
2. Repo secrets: `REDACTION_DENYLIST` (same terms as demo 1) and `ANTHROPIC_API_KEY`. Then re-run the `redaction` job on #28.
3. Local, gitignored: `.redaction-denylist` and `.env` at the repo root.
4. Branch protection on `main`: require `lint`, `test`, `score-replay`, `redaction`, `protected-paths`; allow auto-merge (Settings → General → "Allow auto-merge" too).
5. Settings → Pages → Source: GitHub Actions.
6. Spend limit on the key in the Anthropic Console.
7. Merge #28 (squash), close #29 and delete its branch.

## 7. Risks for M1
- **Strict-mode schema limits (UNKNOWN):** if the API rejects a TOOLS.md schema, S1.5 must open `blocked:architect` because TOOLS.md is protected. Low likelihood given demo 1's pattern.
- **GitHub GraphQL is blocked in cloud Claude sessions** (FACT: 403 here for `gh issue/pr create`). The M1 run uses terminal Claude Code on your machine, where `gh pr merge --auto` (GraphQL) should work. INFERENCE; untested.
- **Redaction** stays red on every PR until the secret exists, and branch protection would then block all merges.
- **First parallel run:** S1.1 (data), S1.2 (tools), S1.4 (agent) and S1.8 (scoring) can start together; S1.6/S1.7 queue behind S1.2 in the scoring lane.

## 8. Harness numbers I can't see
For `docs/HARNESS.md`: how many minutes did this review take, and what does the Anthropic Console show as spend so far? I'll record both as the M0/Gate 1 row.
