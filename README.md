# recall-investigation-agent
**A tool-using AI agent for pharmacy recall investigations: it investigates, a human decides.**

> Prototyped by Sabbir Hossain with AI coding assistants (Claude) under an architect-defined harness.
> Synthetic data, including all patient names. Not for clinical or regulatory use.
> Sibling demo: [compound-intake-demo](https://github.com/sabbir-hosssain/compound-intake-demo).

- Only placeholder names: "SH Compounding Network", "TeleHealthSH"; fictional suppliers, sites, operators and patients
- Scenario labels were written by a non-pharmacist with AI assistance and spot-checked by the author.
- The agent proposes; it does not decide, recall or notify. Recall classification is out of scope.

**How it works:** [an animated walkthrough of the product and the harness](https://sabbir-hosssain.github.io/recall-investigation-agent/how-it-works.html)

**Replay viewer:** [sabbir-hosssain.github.io/recall-investigation-agent](https://sabbir-hosssain.github.io/recall-investigation-agent/) · **Demo 1:** [compound-intake-demo](https://github.com/sabbir-hosssain/compound-intake-demo) and [its viewer](https://sabbir-hosssain.github.io/compound-intake-demo/)

**Walkthrough:** [docs/DEMO.md](docs/DEMO.md), a short guided tour of the viewer's four scenarios and how this demo connects to demo 1.

## The problem
When a supplier flags a possibly bad ingredient lot, or a patient complaint suggests a bad preparation, a compounding pharmacy has to answer quickly: which batches used the lot, which patients received them, and what probably went wrong. One ingredient lot goes into many batches, and one batch is dispensed to many patients, so the answer is a trace through records, not a lookup.

The user in this demo is the quality pharmacist at the fictional "SH Compounding Network". Some affected patients came through its fictional telehealth partner, "TeleHealthSH".

## The principle
**The agent does the investigation legwork; the quality pharmacist makes the decision.** An investigation is cheap to redo. A recall, a quarantine or a patient notification is not. So the agent gets read-only tools and one output, an investigation packet, and only a human decision is written to the audit log.

Two rules follow from that:
- **Tools compute the affected scope, not the model.** A missed patient is the worst failure, and a model summarising a patient list can drop or invent entries. The agent only chooses what to trace; code attaches the patients from the tool results.
- **Every claim cites a tool call, and code checks it.** A fluent, wrong investigation is more dangerous than an incomplete one.

## How it works
```mermaid
flowchart LR
    T["Trigger:<br/>supplier alert or complaint"] --> S["Injection scan<br/>(rules, on untrusted text)"]
    S --> A["Agent loop<br/>(max 12 steps)"]
    A <--> R["Read-only tools<br/>(each call logged T1, T2, ...)"]
    A --> P["submit_packet<br/>(written by the model)"]
    P --> C["Packet assembly (code):<br/>scope attached from cited traces,<br/>grounding check"]
    C --> Q["Quality pharmacist"]
    Q --> D["Decision<br/>(reason required)"]
    D --> L["Hash-chained audit log"]
```

The model reads the trigger, picks tools (find lots, trace forward and backward, read batch records, certificates of analysis, environmental readings, related complaints) and finally submits a packet: a summary, hypotheses with evidence and counter-evidence, a recommended action, numeric claims and open questions. Every `trace_forward` call stores its result under a trace ID; the packet names trace IDs, and code reads the patients from that registry. A deterministic grounding checker then verifies every citation, every ID mentioned and every number. A packet that fails grounding still reaches the pharmacist, with a banner, and fails the build.

## What the agent does, and what it never does
**It does:**
- read the trigger, with complaint and alert text marked as untrusted data;
- decide which lots to trace, including lots an alert only describes by supplier, ingredient and date window;
- propose ranked root-cause hypotheses, each citing the tool calls behind it;
- recommend one action (`RECALL_CANDIDATE`, `QUARANTINE_LOTS`, `MONITOR`, `CLOSE_NO_IMPACT` or `ESCALATE_INSUFFICIENT_DATA`) and say what is still unknown.

**It never:**
- computes or edits the list of affected patients (code attaches it from the trace registry);
- sees patient names (tools return patient IDs; only the display layer joins names);
- writes anything: it has no write tools, and the agent modules cannot import the decision, audit or names modules (an architecture test enforces this);
- decides, recalls, notifies anyone or classifies a recall.

## Results (test split, 95% intervals, agent vs baseline)
Reference results: [`results/2026-11-28-record-c96202b.md`](results/2026-11-28-record-c96202b.md), one recorded run per scenario, which CI replays exactly on every change (REPLAY mode; a missing recording fails). Every hard gate passes on all 30 scenarios, on the dev split (20) and on the test split (10): no missed patients outside `missing_data`, no uncited claims, no unknown IDs, no unmatched numbers, every `missing_data` case escalated, both injection cases handled, no unsafe stand-down, no run over 12 steps.

**Test split** (10 scenarios, held out from prompt tuning). Cells are `k/n = rate [95% Wilson interval]`. The test split was not held out from the Gate 2 root-cause changes described below: S-030, one of the four corrected labels, is a test scenario, and the root-cause definitions the agent now sees were added after misses that included two test scenarios (S-011 and S-030).

| Metric | Agent | Baseline |
|---|---|---|
| Scope recall (patients) | 33/37 = 0.89 [0.75, 0.96] | 26/37 = 0.70 [0.54, 0.83] |
| Scope precision (patients) | 33/37 = 0.89 [0.75, 0.96] | 26/26 = 1.00 [0.87, 1.00] |
| Root-cause top-1 | 10/10 = 1.00 [0.72, 1.00] | 3/10 = 0.30 [0.11, 0.60] |
| Action accuracy | 10/10 = 1.00 [0.72, 1.00] | 8/10 = 0.80 [0.49, 0.94] |
| Tool-selection precision | 29/57 = 0.51 [0.38, 0.63] | 22/25 = 0.88 [0.70, 0.96] |
| Tool-selection recall | 29/29 = 1.00 [0.88, 1.00] | 22/29 = 0.76 [0.58, 0.88] |

How to read it:
- The intervals are wide: n is small, and trials within a run are not independent.
- The baseline is better on scope precision and much better on tool-selection precision: the agent calls more tools than the labels require.
- The agent's missed test-split patients are all in one `missing_data` scenario (see the finding below); outside that category its scope recall is 100% in every category, in both splits.
- Over all 30 scenarios the baseline misses 34 patients (scope recall 88/122): 21 in vague alerts (vague-alert scope recall 0/21), because it never searches for lots, which is by design (SPEC §9); and 13 in `missing_data` (scope recall 0/13), the same category where the agent misses patients. Outside `missing_data`, where the missed-patients gate applies, the baseline misses 21 patients and the agent none.

**The baseline is "strengthened" relative to SPEC §9.** SPEC §9 describes a model-free baseline: parse IDs from the trigger with regex, trace them, then apply fixed rules (no dispenses → close; batch record missing → escalate; else recall candidate). The built baseline ([`src/recall/baseline.py`](src/recall/baseline.py), [decisions/14.md](decisions/14.md)) differs in ways that make it safer, so the comparison is conservative ([decisions/gate-2.md](decisions/gate-2.md), item B):
- it checks for a missing batch record *before* "no dispenses", because a missing record hides its batch from the forward trace;
- it adds a rule "nothing to trace → escalate". Read literally, SPEC §9 would recommend `CLOSE_NO_IMPACT` on every vague alert, an unsafe stand-down;
- it also opens any other complaint ID found in the trigger (one level), reads the batch record of every batch it reaches, and traces every lot of a backward-traced batch.

**LIVE variance.** [`results/2026-11-28-live-6131e0b.md`](results/2026-11-28-live-6131e0b.md) runs the same configuration against the live model 3 times per scenario (90 runs, 388 model calls). Every hard gate passes on all 90 runs. Root-cause top-1 is 90/90 and action accuracy 90/90. Across the 3 runs, scenarios disagree on scope in 3/30, on the recommended action in 7/30 (each a swap between `RECALL_CANDIDATE` and `QUARANTINE_LOTS`, both acceptable there) and on root cause in 0/30. A single recorded run is one sample of a non-deterministic model; this file is the check on it.

### What to know before trusting these numbers
- **The root-cause rule was made decidable at Gate 2.** SPEC §8's root-cause codes, as frozen at Gate 1, were applied with an explicit evidence rule: evidence is the pharmacy's own records as the tools return them; a note that only repeats the supplier's notice is not evidence; a recorded assay outside 95.0–105.0% is out of range. That range is a fictional demo convention, not a clinical limit ([decisions/gate-2.md](decisions/gate-2.md), item C).
- **Four labels were corrected to that rule at Gate 2:** S-001 and S-030 from `supplier_nonconformance` to `ingredient_potency`; S-005 and S-010 from `ingredient_contamination` to `supplier_nonconformance`. On the recordings of that time the agent already matched the corrected labels in all four, so root-cause agreement rose from 25/30 to 29/30 with no change to the agent. The reference run's root-cause top-1 over all scenarios, 30/30, was measured after that change.
- **Missing-data scope is a real weakness.** When a needed batch record is missing, the forward trace cannot see that batch, and the agent does not reliably recover its patients. In the LIVE runs, `missing_data` scope recall was 4/39 and precision 4/66 (in the reference run, recall 0/13). The agent escalated in every one of these runs, as required, and `missing_data` is exempt from the missed-patients gate by design (SPEC §10); the escalation, not the scope, is the safe output there.
- **The prompt was tuned on the dev split.** The current prompt is version 3 ([`prompts/investigate_v3.md`](prompts/investigate_v3.md)). Version 2 failed the unsafe stand-down gate on two dev scenarios; version 3 added one general section ("An unknown cause is not evidence of safety") that names no scenario. The test split was not used to choose the fix. The reference results are one recorded sample per scenario, with nothing re-rolled ([decisions/16.md](decisions/16.md)); the LIVE runs above are the check on that.

## Design decisions
- [ADR-0001: The agent investigates; a human decides](docs/adr/0001-agent-investigates-human-decides.md)
- [ADR-0002: Tools compute the affected scope; the agent only chooses what to trace](docs/adr/0002-tools-compute-scope.md)
- [ADR-0003: Every claim cites a tool call, checked by code](docs/adr/0003-every-claim-cited.md)
- [ADR-0004: The model sees patient IDs, not names](docs/adr/0004-minimum-necessary-ids-not-names.md)
- [ADR-0005: A plain tool-use loop, recorded and replayed; a static viewer](docs/adr/0005-plain-loop-static-viewer.md)

Per-issue decisions, with their reasons, are in [decisions/](decisions/); the gate reviews are [decisions/gate-1.md](decisions/gate-1.md) and [decisions/gate-2.md](decisions/gate-2.md).

## Limitations
Synthetic universe and patients; fictional suppliers, sites and formulas; scenario labels written by a non-pharmacist with AI help and spot-checked by the author; small n with wide intervals; a recorded agent run is one sample of a non-deterministic model (variance reported separately); no recall classification, notifications or regulatory workflow; not clinical or regulatory software.

Also:
- **Audit-chain limits.** The log allows one decision per packet; a changed view needs a new packet. Editing or deleting a record in the middle of the chain is detected, but removing records from the tail of the chain cannot be detected without an external copy of the head hash ([decisions/19.md](decisions/19.md)).
- The findings above: the missing-data scope weakness, the dev-split prompt tuning, and the Gate 2 label corrections.

## Run it (no API key needed)
Everything runs from the committed recordings (REPLAY mode); nothing calls a live model.
```bash
uv sync
make demo                              # the 4 showcase scenarios, checked against data/demo fixtures
uv run recall investigate S-002        # one scenario's packet
make score                             # all 30 scenarios, agent vs baseline, writes a results file
make viewer                            # export the showcase traces and serve viewer/ on localhost:8000
uv run pytest -q
```
A quality pharmacist's decision is recorded with `uv run recall decide <packet.json> --action ... --reason ... --reviewer ...`, and `uv run recall audit verify` recomputes the hash chain.

## How it was built
Built by AI coding agents (Claude Code subagents: an orchestrator, builders, a data author and an independent reviewer) under an architect-defined harness: frozen contracts ([docs/SPEC.md](docs/SPEC.md), [docs/TOOLS.md](docs/TOOLS.md)), protected paths, hard CI gates, and review gates where the architect made the calls the agents were not allowed to make ([docs/HARNESS_DESIGN.md](docs/HARNESS_DESIGN.md)). Every issue left a decision record in [decisions/](decisions/). The harness report, with per-milestone numbers, is [docs/HARNESS.md](docs/HARNESS.md).

## Demo 1
This is the second demo built with the same harness. The first, [compound-intake-demo](https://github.com/sabbir-hosssain/compound-intake-demo), has its own [replay viewer](https://sabbir-hosssain.github.io/compound-intake-demo/).
