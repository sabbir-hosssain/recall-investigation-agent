# recall-investigation-agent — agent constitution

Read this, then STATE.md, then your issue. Nothing else unless the issue needs it.

## What this is
A public demo: a supplier alert or complaint → an AI agent investigates with read-only deterministic tools → an investigation packet (scope attached by code, every claim cited) → a quality pharmacist decides → hash-chained audit. Spec: docs/SPEC.md. Tool contracts: docs/TOOLS.md. Plan: docs/PLAN.md. Process: docs/HARNESS_DESIGN.md. Sibling: compound-intake-demo.

## Invariants
1. The agent never computes the affected scope. Tools compute it; code attaches it from the trace registry.
2. The agent has no write tools. src/recall/agent.py and adapters/ never import audit, decision or names.
3. Every packet claim cites a tool call; the grounding checker must pass. Never relax it to make a scenario pass.
4. Tools return patient IDs, never names. Only names.py reads patient names, for display.
5. CI never calls a live model: REPLAY only; a missing recording is a failure. Send no sampling parameters; tool_choice auto.
6. Don't edit protected paths (.claude/protected-paths.txt). Need to? Open a blocked:architect issue.
7. Fix failures in code or a new prompt version. Never change labels, gates or tests to pass. Tests pin outcomes, not tuned values.
8. Public repo: placeholders only ("SH Compounding Network", "TeleHealthSH"); synthetic data only; `<repo-root>` instead of personal paths.
9. The key lives only in <repo-root>/.env. Live steps start with: env -u ANTHROPIC_API_KEY uv run --env-file <repo-root>/.env … Never read, print or export it.

## Commands
- uv sync · uv run ruff check . · uv run pytest -q
- make universe · make score · make demo · make traces
- uv run python scripts/redaction_check.py
Run commands one at a time: no chains, heredocs or wrapper scripts. If a command is blocked, report it in the PR.

## Layout
src/recall/{schema,store,tools,injection,agent,packet,grounding,baseline,names,decision,audit,trace,cli}.py · src/recall/adapters/ · prompts/ · data/{formulas,generator,scenarios,universe}/ · scoring/ · viewer/ · results/ · decisions/ · docs/ · tests/ (tests/data/ = data-author)

## Definition of done (per issue)
AC checked in the PR · tests added and passing · CI green on the head SHA · reviewer verdict on GitHub (label + comment quoting the SHA and test count) · decisions/<n>.md written · STATE.md rewritten by the orchestrator at merge (nobody else touches it).

## Style
Python 3.12, type hints, Pydantic v2, small functions, no frameworks beyond the SPEC stack. Prefer boring code.
