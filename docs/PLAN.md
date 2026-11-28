# PLAN — recall-investigation-agent

Milestone → epic → story. **Each story becomes one GitHub issue** with its acceptance criteria (AC), lane, dependencies and file list. Sizes: S ≈ 1 agent session, M ≈ 2. Lanes: `lane:data` (data-author), `lane:tools`, `lane:agent`, `lane:scoring` (builders). One active issue per lane; up to 4 in parallel.

**Every issue's file list includes** `decisions/<issue>.md` and the test file(s) (H12).
**Inferred dependencies:** an issue whose only unmet dependency is inferred may start early; its merge waits until the dependency is on `main` and the reviewer re-checks the affected AC (demo 1 rule).
**Cut order:** S2.9 judge → S2.8 variance → S3.4 viewer polish (keep S3.3 minimal) → test split to 8. Never cut M4 or a hard gate.

---

## M0 — Bootstrap  ·  Gate 1
*Done directly by the setup session; not created as issues.*
- **E0.1 Copy the proven harness** from `compound-intake-demo@17abb19`, adapted (list in the bootstrap pack).
- **E0.2 Write the new files** from the bootstrap pack; `pyproject.toml` (uv, Python 3.12, ruff, pytest, pydantic, anthropic, pyyaml); package `src/recall/`; MIT license.
- **E0.3 Freeze the contracts:** `src/recall/schema.py` from SPEC §4 (models only, with round-trip tests) and `docs/TOOLS.md` from SPEC §5 (each tool's JSON input and output schema, with an example). Both protected after Gate 1.
- **E0.4 Copy the data** from demo 1: `data/formulas/SHF-001..015.yaml`, `ingredient_master.yaml`.
- **E0.5 GitHub:** labels, milestones M1–M4, one issue per story below.

**M0 exit:** CI green on the skeleton · the hook blocks a protected-path edit (shown in the PR) · the protected-paths workflow fails on a planted change in a throwaway branch · all issues exist · STATE.md initialised · `docs/PROJECT_BRIEF.md` committed · Gate 1 packet posted.

---

## M1 — Walking skeleton: 3 scenarios end to end in REPLAY

| Story | Lane | Size | Dep | Goal and AC |
|---|---|---|---|---|
| **S1.1 Mini universe** | data | M | — | Generator skeleton (`data/generator/`) and 3 scenario specs (explicit_alert, complaint_to_lot, no_impact) on 1 site: ~6 lots, ~8 batches, ~20 patients. *AC:* `make universe` builds it deterministically (same seed → identical bytes); `tests/data/` validates it against `schema.py` and checks each spec's labelled edges exist |
| **S1.2 Store and traces** | tools | M | — | JSONL → in-memory SQLite loader; `trace_forward`, `trace_backward`, trace registry. *AC:* unit tests on a hand-built fixture graph (not the generator); patient IDs only |
| **S1.3 Remaining read tools** | tools | M | S1.2 | `get_trigger`, `find_lots`, `get_batch_record`, `get_env_readings`, `get_coa`, `find_related_complaints` per TOOLS.md. *AC:* contract tests per tool; read-only proof test (store hash unchanged) |
| **S1.4 Adapter and recordings** | agent | M | — | Port demo 1's `adapters/` for multi-turn tool use: REPLAY/RECORD/LIVE, recording per turn, no sampling params, `tool_choice: auto`. *AC:* REPLAY with no recording raises; no network in CI; a test pins the request shape |
| **S1.5 Agent loop v1** | agent | M | S1.3 (inferred), S1.4 | `agent.py` + `prompts/investigate_v1.md` + `submit_packet` schema; step cap 12; trajectory logging. *AC:* runs a scripted fake client end to end in tests |
| **S1.6 Packet assembly and grounding** | scoring | M | S1.2 | `packet.py` (scope from the registry, metadata) and `grounding.py` (SPEC §7 checks 1–5). *AC:* one test per grounding rule, with failing and passing fixtures |
| **S1.7 Scoring harness v0** | scoring | M | S1.6 | `scoring/run.py`: run scenarios in REPLAY, compute the hard gates, write a uniquely named results file. *AC:* `make score` runs in CI as the `score-replay` job |
| **S1.8 Architecture tests** | scoring | S | — | Port demo 1's import-graph test: agent modules can't reach `audit`, `decision` or `names`; the tool registry exposes only read functions. *AC:* the test fails on a planted import (shown in the test) |
| **S1.9 Record the skeleton** | agent | S | S1.1, S1.5, S1.7 | RECORD the 3 scenarios with the env-file prefix (H10). *AC:* the CI REPLAY of the 3 passes every hard gate; `grep -rl sk-ant` finds nothing |

**M1 exit:** on `main`, `make score` runs the 3 scenarios in REPLAY in CI with every hard-gate check active and passing.

---

## M2 — Full universe, scenarios, baseline, metrics  ·  Gate 2

| Story | Lane | Size | Dep | Goal and AC |
|---|---|---|---|---|
| **S2.1 Full universe** | data | M | S1.1 | 3 sites, ~40 lots, ~60 batches, ~300 dispenses, ~150 synthetic patients (targets set before S2.2; actual after S2.2's 30 specs: 120 lots, 139 batches, 454 dispenses, 292 patients, accepted at Gate 2), rooms, readings, TeleHealthSH channel. *AC:* deterministic build; `tests/data/` validates sizes, referential integrity, `synthetic: true` |
| **S2.2 Scenario set** | data | M | S2.1 | ~30 specs across the 8 categories (SPEC §8), dev 20 / test 10 stratified. Injection text only in adversarial specs. *AC:* schema-valid; a counts script prints the category × split table; every labelled edge exists in the universe |
| **S2.3 Injection scan** | tools | S | — | `injection.py` patterns, versioned; result surfaced via `get_trigger`. *AC:* positive and negative unit tests; never alters the text |
| **S2.4 Agent hardening** | agent | M | S2.2 (inferred) | Prompt v2 if needed (new file, never edit v1); budget-exhaustion escalation; handling of missing records. *AC:* fake-client tests for every terminal state |
| **S2.5 Baseline** | scoring | S | S1.3 | SPEC §9. *AC:* runs on all scenarios in under 5 seconds |
| **S2.6 Metrics** | scoring | M | S2.2, S2.5 | Every SPEC §10 metric, Wilson intervals, per split and category, agent vs baseline; hard gates drive the exit code. *AC:* a results file with all tables; tests pin outcomes, not tuned values (H7) |
| **S2.7 Record the full set** | agent | S | S2.2, S2.4, S2.6 | One RECORD pass over all scenarios (cap: scenarios × 12 turns + 10). *AC:* CI REPLAY covers the full set; call count logged in the decisions file |
| **S2.8 Variance** *(cuttable)* | agent | S | S2.7 | 3 LIVE runs; disagreement rates for scope, action and root cause. *AC:* a results section; recordings unchanged |
| **S2.9 Judge** *(stretch; cut at Gate 2)* | scoring | S | S2.7 | Rubric judge on packet clarity (soft); `scoring/judge_labels.yaml` placeholder for the architect's 10 labels. *AC:* agreement computed once labels exist |

**M2 exit / Gate 2:** hard gates pass on dev and test · the packet includes 6 randomly sampled scenarios (fixed seed) for label spot-check, the agent-vs-baseline table, and every failing or borderline case. **After Gate 2 the architect creates `data/scenarios/LOCKED`;** scenarios and the universe become protected.

---

## M3 — Decision, audit, viewer

| Story | Lane | Size | Dep | Goal and AC |
|---|---|---|---|---|
| **S3.1 Decision and audit chain** | tools | M | S1.6 | Port demo 1's audit chain; `decision.py`; `recall decide`, `recall audit verify`. *AC:* tamper test; reason required; no update or delete API |
| **S3.2 CLI and demo** | agent | S | S2.7 | `recall investigate <scenario>` prints the packet with names joined; `make demo` runs the 4 showcase scenarios in REPLAY and checks their fixtures. *AC:* works from a fresh clone with no key |
| **S3.3 Trace export and viewer** | scoring | M | S2.7 | `recall trace` → `viewer/traces/*.json`; `viewer/` per SPEC §12; Pages workflow; drift test. *AC:* drift test fails on any difference; simulated decisions write nothing; the page carries the honesty lines |
| **S3.4 Viewer polish** *(cuttable)* | scoring | S | S3.3 | Clickable citations, grounding panel, link to demo 1. *AC:* manual check list in the PR |
| **S3.5 Showcase fixtures** | data | S | S2.2 | Fixtures for the 4 showcase scenarios with expected outcomes, plus tests under `tests/data/`. *AC:* `make demo` matches them |

**M3 exit:** a fresh clone with no API key runs `make demo`; the Pages site is live.

---

## M4 — Publish  ·  Gate 3

| Story | Lane | Size | Dep | Goal and AC |
|---|---|---|---|---|
| **S4.1 Final LIVE results** | agent | S | M3 | LIVE ×3 over all scenarios (not RECORD, so CI numbers stay put). *AC:* a uniquely named results file committed; every hard gate passes in all runs |
| **S4.2 README** | scoring | M | S4.1 | Problem → principle → flow (Mermaid) → what the agent does and never does → results (test split, CIs, vs baseline) → design decisions (ADR links) → limitations (SPEC §13 verbatim) → run it → how it was built → link to demo 1. *AC:* `tests/test_readme.py` re-derives every number it shows; the honesty checklist passes |
| **S4.3 DEMO.md** | scoring | S | S3.3 | A 3–5 minute walkthrough of the viewer's 4 scenarios, plus a 60-second "two demos, one story" bridge to demo 1. *AC:* every command shown is tested |
| **S4.4 HARNESS.md** | scoring | S | — | Per-milestone metrics, a comparison with demo 1's run, and "what I'd change". *AC:* every cell has a source or names who supplies it |

**M4 exit / Gate 3:** the architect reads README and DEMO.md, tags `v0.1`, makes the repo public.

---

## Issue template
```
Title: [S1.5] Agent loop v1
Labels: lane:agent, ready, M1
Milestone: M1
## Goal
<one sentence>
## Acceptance criteria
- [ ] ...
## Files expected to change
- src/recall/agent.py, prompts/investigate_v1.md, tests/test_agent.py, decisions/<n>.md
## Out of scope
## Dependencies
- S1.4 (hard), S1.3 (inferred: may start, merge waits)
## Check also (orchestrator, optional)
<details><summary>Agent notes</summary>
</details>
```
