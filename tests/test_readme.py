"""S4.2: the README. Every number it shows is re-derived here from the committed files it cites.

The results files are found through the README's own links, so a later reference run keeps these tests meaningful:
the numbers are read from whichever committed file the README names, never copied into this file.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from recall import agent

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


# ---------- helpers ----------

def sections(text: str) -> dict[str, str]:
    """`## Heading` → body (up to the next `## `)."""
    parts = re.split(r"^## (.+)$", text, flags=re.MULTILINE)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts), 2)}


def section(title_start: str) -> str:
    hits = [body for title, body in sections(README).items() if title.startswith(title_start)]
    assert len(hits) == 1, f"README needs exactly one '## {title_start}…' section"
    return hits[0]


def table_rows(text: str) -> list[list[str]]:
    """Rows of the first Markdown table in `text`, without its header and separator."""
    rows: list[list[str]] = []
    started = False
    for line in text.splitlines():
        if line.startswith("|"):
            started = True
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif started:
            break
    assert len(rows) >= 2, "no table found"
    return rows[2:]


def under(text: str, heading: str) -> str:
    """Text after the first line that starts with `heading`."""
    idx = text.find("\n" + heading)
    assert idx >= 0, f"heading {heading!r} not found"
    return text[idx + 1:]


def cells(text: str, heading: str) -> dict[str, list[str]]:
    """First table under `heading`, keyed by its first column."""
    return {row[0]: row[1:] for row in table_rows(under(text, heading))}


def kn(cell: str) -> str:
    m = re.match(r"(\d+/\d+)", cell)
    assert m, f"no k/n in {cell!r}"
    return m.group(1)


def linked_results(mode: str) -> Path:
    m = re.search(rf"\]\((results/\d{{4}}-\d{{2}}-\d{{2}}-{mode}-[0-9a-f]+\.md)\)", README)
    assert m, f"README must link a committed {mode} results file"
    path = ROOT / m.group(1)
    assert path.is_file(), f"{m.group(1)} is not committed"
    return path


RECORD = linked_results("record").read_text(encoding="utf-8")
LIVE = linked_results("live").read_text(encoding="utf-8")
GATE2 = (ROOT / "decisions/gate-2.md").read_text(encoding="utf-8")
SPEC = (ROOT / "docs/SPEC.md").read_text(encoding="utf-8")
GATES = yaml.safe_load((ROOT / "scoring/gates.yaml").read_text(encoding="utf-8"))
RESULTS = section("Results")


# ---------- structure ----------

def test_sections_follow_the_planned_order() -> None:
    expected = ["The problem", "The principle", "How it works", "What the agent does", "Results", "Design decisions",
                "Limitations", "Run it", "How it was built", "Demo 1"]
    titles = list(sections(README))
    positions = [next(i for i, t in enumerate(titles) if t.startswith(e)) for e in expected]
    assert positions == sorted(positions)


def test_flow_is_a_mermaid_diagram() -> None:
    assert "```mermaid" in section("How it works")


def test_every_relative_link_resolves() -> None:
    for target in re.findall(r"\]\(([^)]+)\)", README):
        if target.startswith(("http://", "https://", "#")):
            continue
        assert (ROOT / target).exists(), f"broken link: {target}"


# ---------- results ----------

def test_results_cite_the_reference_record_and_the_live_variance_file() -> None:
    assert "record" in linked_results("record").name and "live" in linked_results("live").name
    assert "REPLAY" in RESULTS


def test_results_table_is_the_reference_test_split_with_intervals() -> None:
    reference = table_rows(under(RECORD, "### Split: test"))
    shown = table_rows(RESULTS)
    assert shown == reference
    assert all(re.search(r"\[\d\.\d\d, \d\.\d\d\]", c) for row in shown for c in row[1:])


def test_hard_gate_claims_match_the_reference_file() -> None:
    assert "**Hard gates: PASS**" in RECORD
    assert "Every hard gate passes" in RESULTS
    total = re.search(r"scenarios run: (\d+) \(1 run", RECORD).group(1)
    dev = re.search(r"### Split: dev \(agent runs: (\d+)", RECORD).group(1)
    test = re.search(r"### Split: test \(agent runs: (\d+)", RECORD).group(1)
    assert f"all {total} scenarios" in RESULTS
    assert f"dev split ({dev})" in RESULTS and f"test split ({test})" in RESULTS
    assert f"Test split** ({test} scenarios" in RESULTS
    steps = GATES["max_steps"]
    assert f"over {steps} steps" in RESULTS and f"max {steps} steps" in section("How it works")


def _misses(cell: str) -> int:
    k, n = map(int, kn(cell).split("/"))
    return n - k


def test_baseline_missed_patients_total_and_split_by_category() -> None:
    overall = cells(under(RECORD, "### Split: all"), "| Metric")["Scope recall (patients)"][1]
    total = _misses(overall)
    by_category = {cat: _misses(row[1])
                   for cat, row in cells(under(RECORD, "### Scope recall (patients)"), "| Category").items()
                   if not row[1].startswith("n/a") and _misses(row[1])}
    assert sum(by_category.values()) == total  # the categories account for every missed patient
    gated = int(cells(under(RECORD, "## Baseline against the hard gates"), "| Gate")["missed_patients_max"][-2])
    assert gated == total - by_category.get("missing_data", 0)  # the gate excludes missing_data
    agent_rows = table_rows(under(RECORD, "## Hard gates"))
    agent_gated = int(next(r for r in agent_rows if r[:2] == ["missed_patients_max", "all"])[-2])

    bullet = next(line for line in RESULTS.splitlines() if "the baseline misses" in line)
    assert f"baseline misses {total} patients (scope recall {kn(overall)})" in bullet
    labels = {"vague_alert": "vague alerts (vague-alert scope recall {kn})", "missing_data": "`missing_data` (scope recall {kn})"}
    recall = cells(under(RECORD, "### Scope recall (patients)"), "| Category")
    assert set(by_category) <= set(labels), f"README bullet does not cover {set(by_category) - set(labels)}"
    for cat, missed in by_category.items():
        assert f"{missed} in " + labels[cat].format(kn=kn(recall[cat][1])) in bullet
    assert agent_gated == 0
    assert f"the baseline misses {gated} patients and the agent none" in bullet


def test_agent_scope_recall_is_full_outside_missing_data() -> None:
    recall = cells(under(RECORD, "### Scope recall (patients)"), "| Category")
    for category, (agent_cell, _) in recall.items():
        if category != "missing_data" and not agent_cell.startswith("n/a"):
            k, n = map(int, kn(agent_cell).split("/"))
            assert k == n, category
    assert "100% in every category" in RESULTS
    # the test split's missed patients are those of its missing_data runs, all in one scenario
    runs = table_rows(under(RECORD, "## Runs"))
    missed = [r for r in runs if r[2] == "test" and r[8] != "-"]
    assert {r[1] for r in missed} == {"missing_data"} and len({r[0] for r in missed}) == 1
    k, n = map(int, kn(table_rows(under(RECORD, "### Split: test"))[0][1]).split("/"))
    assert n - k == sum(len(r[8].split(",")) for r in missed)


def test_strengthened_baseline_is_disclosed_with_how_it_differs() -> None:
    assert "strengthened" in RESULTS and "SPEC §9" in RESULTS and "item B" in RESULTS
    assert "keep the strengthened baseline" in GATE2.lower()
    assert "(decisions/14.md)" in RESULTS and "(src/recall/baseline.py)" in RESULTS
    assert "nothing to trace → escalate" in RESULTS and "missing batch record" in RESULTS


def test_live_variance_numbers_come_from_the_live_file() -> None:
    runs = re.search(r"scenarios run: (\d+) \((\d+) run\(s\) each\) · model calls this run: (\d+)", LIVE)
    total, per, calls = runs.groups()
    assert "**Hard gates: PASS**" in LIVE
    assert f"{per} times per scenario ({total} runs, {calls} model calls)" in RESULTS
    assert f"Every hard gate passes on all {total} runs" in RESULTS
    variance = cells(under(LIVE, "## Variance across runs"), "| Field")
    assert f"on scope in {kn(variance['Scope'][0].split()[0])}" in RESULTS
    assert f"action in {kn(variance['Action'][0].split()[0])}" in RESULTS
    assert f"on root cause in {kn(variance['Root cause'][0].split()[0])}" in RESULTS
    all_split = cells(under(LIVE, "### Split: all"), "| Metric")
    assert f"Root-cause top-1 is {kn(all_split['Root-cause top-1'][0])}" in RESULTS
    assert f"action accuracy {kn(all_split['Action accuracy'][0])}" in RESULTS


def test_missing_data_scope_finding() -> None:
    recall = kn(cells(under(LIVE, "### Scope recall (patients)"), "| Category")["missing_data"][0])
    precision = kn(cells(under(LIVE, "### Scope precision (patients)"), "| Category")["missing_data"][0])
    reference = kn(cells(under(RECORD, "### Scope recall (patients)"), "| Category")["missing_data"][0])
    assert f"scope recall was {recall} and precision {precision}" in RESULTS
    assert f"recall {reference}" in RESULTS
    assert "exempt from the missed-patients gate by design" in RESULTS
    assert GATES["escalation_recall_min"] == 1.0 and "escalated in every one" in RESULTS


# ---------- Gate 2 disclosures ----------

def test_root_cause_rule_and_assay_range() -> None:
    lo, hi = re.search(r"\*\*(\d+\.\d+)–(\d+\.\d+)%\*\*", GATE2).groups()
    assert f"**{lo}–{hi}%**" in SPEC  # the same range reached the SPEC
    assert f"outside {lo}–{hi}% is out of range" in RESULTS
    assert "fictional demo convention" in RESULTS and "item C" in RESULTS
    assert "only repeats the supplier's notice is not evidence" in RESULTS


def test_four_label_corrections_and_their_effect() -> None:
    pairs = re.findall(r"(S-\d{3}) and (S-\d{3}) `(\w+)` → `(\w+)`", GATE2)
    assert len({s for a, b, *_ in pairs for s in (a, b)}) == 4
    for a, b, old, new in pairs:
        assert f"{a} and {b} from `{old}` to `{new}`" in RESULTS
    before, after = re.search(r"from (\d+/\d+) to (\d+/\d+) with no change to the agent", GATE2).groups()
    assert f"rose from {before} to {after} with no change to the agent" in RESULTS
    assert "corrected to that rule at Gate 2" in RESULTS
    reference = kn(cells(under(RECORD, "### Split: all"), "| Metric")["Root-cause top-1"][0])
    assert f"root-cause top-1 over all scenarios, {reference}, was measured after that change" in RESULTS


def test_dev_driven_prompt_tuning_is_disclosed() -> None:
    prompt = f"prompts/investigate_v{agent.PROMPT_VERSION}.md"
    assert (ROOT / prompt).is_file()
    assert f"({prompt})" in RESULTS and f"version {agent.PROMPT_VERSION}" in RESULTS
    assert "tuned on the dev split" in RESULTS and "one recorded sample per scenario" in RESULTS
    assert "test split was not used to choose the fix" in (ROOT / "decisions/16.md").read_text(encoding="utf-8")


def test_audit_chain_limits_are_disclosed() -> None:
    limits = section("Limitations")
    assert "one decision per packet" in limits and "head hash" in limits and "(decisions/19.md)" in limits
    assert "truncation" in (ROOT / "decisions/19.md").read_text(encoding="utf-8")


# ---------- limitations, honesty, links ----------

def test_limitations_quote_spec_section_13_verbatim() -> None:
    body = SPEC.split("## 13. Limitations", 1)[1].split("\n", 1)[1].strip().split("\n## ")[0].strip()
    assert body and body in section("Limitations")


HONESTY_LINES = [
    'Only placeholder names: "SH Compounding Network", "TeleHealthSH"; fictional suppliers, sites, operators and patients',
    "> Prototyped by Sabbir Hossain with AI coding assistants (Claude) under an architect-defined harness.",
    "Synthetic data, including all patient names. Not for clinical or regulatory use.",
    "Scenario labels were written by a non-pharmacist with AI assistance and spot-checked by the author.",
    "The agent proposes; it does not decide, recall or notify. Recall classification is out of scope.",
]


@pytest.mark.parametrize("line", HONESTY_LINES)
def test_honesty_checklist_line_present_verbatim(line: str) -> None:
    assert line in README


def test_links_demo_1_its_viewer_and_this_repos_viewer() -> None:
    demo1_viewer = re.search(r'href="(https://[^"]+compound-intake-demo/)"', (ROOT / "viewer/index.html").read_text())
    assert demo1_viewer and f"({demo1_viewer.group(1)})" in README
    assert "(https://github.com/sabbir-hosssain/compound-intake-demo)" in README
    assert "(https://sabbir-hosssain.github.io/recall-investigation-agent/)" in README
    assert "compound-intake-demo" in section("Demo 1")


def test_links_the_demo_walkthrough() -> None:
    assert "(docs/DEMO.md)" in README  # the relative-link test checks it resolves


def test_design_decisions_link_every_adr() -> None:
    body = section("Design decisions")
    adrs = sorted((ROOT / "docs/adr").glob("*.md"))
    assert adrs
    for adr in adrs:
        assert f"(docs/adr/{adr.name})" in body


FORBIDDEN = [r"clinically validated", r"validated for (clinical|regulatory)", r"regulatory(ly)? (approved|cleared)",
             r"\bFDA\b", r"production[- ]ready", r"in production", r"used by (real )?pharmac", r"deployed (at|in)",
             r"HIPAA", r"real patients", r"\bcertified\b", r"\bcompliant\b"]


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_no_claim_of_validation_or_production_use(pattern: str) -> None:
    assert not re.search(pattern, README, flags=re.IGNORECASE)


# ---------- catch-all: every number has a source ----------

SOURCES = [RECORD, LIVE, GATE2, SPEC, (ROOT / "scoring/gates.yaml").read_text(encoding="utf-8"),
           *[(ROOT / f"decisions/{n}.md").read_text(encoding="utf-8") for n in (14, 16, 17, 19)]]
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:/\d+)?(?![\w/])")


def prose_numbers(text: str) -> set[str]:
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)       # commands and the diagram (checked above)
    text = re.sub(r"`[^`]*`", " ", text)                      # code: paths, codes, action names
    text = re.sub(r"!?\[[^\]]*\]\([^)]*\)", " ", text)        # links: file names and URLs
    return set(NUMBER.findall(text))


def test_every_number_in_the_readme_appears_in_a_cited_source() -> None:
    corpus = set()
    for source in SOURCES:
        found = set(NUMBER.findall(source))
        # a miss count n - k is derived from a k/n in the source (its meaning is checked by a specific test)
        corpus |= found | {str(int(n) - int(k)) for k, n in (f.split("/") for f in found if "/" in f)}
    missing = sorted(prose_numbers(README) - corpus)
    assert not missing, f"numbers with no committed source: {missing}"
