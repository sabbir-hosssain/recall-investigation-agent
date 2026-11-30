"""S4.5: the "How it works" page and the overview.json it reads.

Drift: overview.json is regenerated (REPLAY, as `recall trace` does) and compared byte for byte with the committed
copy, so the page can't show a figure the code and the committed files no longer produce. Fix a failure with
`make traces` and commit the result, never by editing the JSON or this test.

The page checks are static: every figure on the page must come from overview.json (no digit typed into the HTML or
the JS, apart from a short structural allow-list), the page reads nothing but overview.json and makes no external
request, and it carries the same honesty lines as the replay viewer. Each check is shown to catch a planted violation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_readme import FORBIDDEN  # pytest puts tests/ on sys.path
from test_trace_drift import CREDIT, WRITE_MARKERS

from recall import tools, trace
from recall.adapters.anthropic_client import Mode, ModelClient
from recall.cli import main
from recall.grounding import GroundingCode
from recall.names import patient_names
from recall.store import Store

REPO = Path(__file__).resolve().parents[1]
VIEWER = REPO / "viewer"
PAGE = VIEWER / "how-it-works.html"
JS = VIEWER / "how-it-works.js"
CSS = VIEWER / "how-it-works.css"
PAGES_URL = "https://sabbir-hosssain.github.io/recall-investigation-agent/how-it-works.html"
DEMO1 = "https://sabbir-hosssain.github.io/compound-intake-demo/"
ALLOWED_URL_PREFIXES = ("https://github.com/sabbir-hosssain/recall-investigation-agent",
                        "https://sabbir-hosssain.github.io/compound-intake-demo",
                        "https://sabbir-hosssain.github.io/recall-investigation-agent")
# Structural text that may carry a digit: the interval level, the sibling demo's name and heading tag names in markup
# the JS builds. Gate names are not here: they come from overview.json, with whether each is signed off.
ALLOWED_DIGIT_TEXT = (r"95%", r"\b[Dd]emo 1\b", r"(?<![\w-])h[1-6](?![\w-])")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(REPO / "data" / "universe")


@pytest.fixture(scope="module")
def rendered(store: Store) -> dict[str, str]:
    return trace.render_all(client=ModelClient(mode=Mode.REPLAY), store=store)


@pytest.fixture(scope="module")
def overview_text(rendered: dict[str, str], store: Store) -> str:
    return trace.render_overview(rendered, client=ModelClient(mode=Mode.REPLAY), store=store)


@pytest.fixture(scope="module")
def overview(overview_text: str) -> dict:
    return json.loads(overview_text)


# --- drift -----------------------------------------------------------------------------------------------------------


def test_committed_overview_matches_a_fresh_export(overview_text: str) -> None:
    assert trace.overview_diff(trace.DEFAULT_OVERVIEW, overview_text) == [], \
        "viewer/overview.json is out of date: run `make traces` and commit"


def test_overview_export_is_deterministic(rendered: dict[str, str], store: Store, overview_text: str) -> None:
    assert trace.render_overview(rendered, client=ModelClient(mode=Mode.REPLAY), store=store) == overview_text


def test_overview_diff_reports_a_changed_or_missing_file(tmp_path: Path, overview_text: str) -> None:
    path = tmp_path / trace.OVERVIEW
    assert trace.overview_diff(path, overview_text) == [f"missing: {trace.OVERVIEW}"]
    path.write_text(overview_text, encoding="utf-8")
    assert trace.overview_diff(path, overview_text) == []
    path.write_text(overview_text.replace('"', "'", 1), encoding="utf-8")  # one character
    assert trace.overview_diff(path, overview_text) == [f"drifted: {trace.OVERVIEW}"]


def test_trace_check_command_fails_on_overview_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECALL_MODE", "replay")
    out, ov = tmp_path / "traces", tmp_path / trace.OVERVIEW
    assert main(["trace", "--out", str(out), "--overview", str(ov)]) == 0
    assert main(["trace", "--out", str(out), "--overview", str(ov), "--check"]) == 0
    ov.write_text(read(ov) + " ", encoding="utf-8")
    assert main(["trace", "--out", str(out), "--overview", str(ov), "--check"]) == 1


def test_default_trace_command_also_writes_the_overview(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`make traces` (no options) refreshes viewer/overview.json; pointed elsewhere here so the tree is untouched."""
    monkeypatch.setenv("RECALL_MODE", "replay")
    monkeypatch.setattr(trace, "DEFAULT_OUT", tmp_path / "traces")
    monkeypatch.setattr(trace, "DEFAULT_OVERVIEW", tmp_path / trace.OVERVIEW)
    assert main(["trace"]) == 0
    assert (tmp_path / trace.OVERVIEW).is_file()
    assert main(["trace", "--check"]) == 0


# --- content: the S-008 story is the code-attached scope, IDs only ---------------------------------------------------


def test_investigation_is_the_vague_alert_showcase(overview: dict, rendered: dict[str, str]) -> None:
    inv = overview["investigation"]
    data = json.loads(rendered[trace.file_name(trace.FANOUT_SCENARIO)])
    assert inv["scenario"] == trace.FANOUT_SCENARIO == trace.SHOWCASE[0]
    assert inv["category"] == "vague_alert"
    affected = data["packet"]["affected"]
    assert inv["patient_ids"] == affected["patient_ids"] and inv["lot_ids"] == affected["lot_ids"]
    assert [b["batch_id"] for b in inv["batches"]] == affected["batch_ids"]
    assert [d["dispense_id"] for d in inv["dispenses"]] == affected["dispense_ids"]
    assert inv["counts"] == affected["counts"]
    assert [(c["call_id"], c["tool"]) for c in inv["tool_calls"]] == \
        [(c["call_id"], c["tool"]) for c in data["packet"]["trajectory"]]
    assert inv["grounding"]["passed"] == data["packet"]["grounding"]["passed"]


def test_fanout_edges_connect_the_attached_ids(overview: dict) -> None:
    inv = overview["investigation"]
    lots, batches = set(inv["lot_ids"]), {b["batch_id"] for b in inv["batches"]}
    assert all(b["lot_ids"] and set(b["lot_ids"]) <= lots for b in inv["batches"])
    assert all(d["batch_id"] in batches and d["patient_id"] in inv["patient_ids"] for d in inv["dispenses"])
    assert {d["patient_id"] for d in inv["dispenses"]} == set(inv["patient_ids"])


def test_overview_carries_patient_ids_never_names(overview_text: str, overview: dict, store: Store) -> None:
    names = patient_names(store, overview["investigation"]["patient_ids"])
    assert names  # not vacuous
    for name in names.values():
        assert name not in overview_text


def test_tool_calls_are_read_only_and_checks_are_the_grounding_codes(overview: dict) -> None:
    inv = overview["investigation"]
    assert inv["tool_calls"] and all(c["read_only"] and c["tool"] in tools.TOOLS for c in inv["tool_calls"])
    assert inv["tool_catalogue"] == list(tools.TOOLS)
    assert [c["code"] for c in inv["grounding"]["checks"]] == [code.value for code in GroundingCode]


# --- content: results and harness numbers come from the scoring code and the committed files ----------------------


def table(text: str, heading: str) -> dict[str, list[str]]:
    rows = trace._table(text, heading)
    return {r[0]: r[1:] for r in rows[1:]}


def test_test_split_metrics_reproduce_the_reference_results(overview: dict) -> None:
    """Scoring the replayed test split gives exactly the table in the record file the README cites."""
    reference = table(read(trace.readme_results("record")), "### Split: test")
    shown = {m["metric"]: [m["agent"]["cell"], m["baseline"]["cell"]] for m in overview["results"]["metrics"]}
    assert shown == reference
    n_test = int(re.search(r"### Split: test \(agent runs: (\d+)", read(trace.readme_results("record"))).group(1))
    assert overview["results"]["scenarios"] == n_test


def test_live_variance_matches_the_live_file(overview: dict) -> None:
    live = read(trace.readme_results("live"))
    variance = table(live, "## Variance across runs")
    assert {d["field"]: d["cell"] for d in overview["variance"]["disagree"]} == \
        {field: cells[0] for field, cells in variance.items()}
    runs, per, calls = re.search(r"scenarios run: (\d+) \((\d+) run\(s\) each\) · model calls this run: (\d+)", live).groups()
    v = overview["variance"]
    assert (v["runs"], v["runs_per_scenario"], v["model_calls"]) == (int(runs), int(per), int(calls))
    recall = table(live, "### Scope recall (patients)")["missing_data"][0]
    assert recall.startswith(v["missing_data"]["scope_recall"]["cell"].split(" ")[0])


def test_label_corrections_come_from_gate_2(overview: dict) -> None:
    lc = overview["label_corrections"]
    gate2 = read(trace.GATE2_PATH)
    assert lc["scenarios"] and all(s in gate2 for s in lc["scenarios"])
    assert f"from {lc['before']['k']}/{lc['before']['n']} to {lc['after']['k']}/{lc['after']['n']}" in gate2


def test_label_corrections_name_the_corrected_test_scenarios(overview: dict) -> None:
    """Gate 3: the page must not imply the test split was untouched by the Gate 2 root-cause changes."""
    lc = overview["label_corrections"]
    assert lc["test_split"] == [s for s in lc["scenarios"] if trace._scenario_split(s) == "test"]
    assert lc["test_split"], "S-030 is a corrected test-split label (decisions/gate-2.md, item C)"
    js = read(VIEWER / "how-it-works.js")
    assert "lc.test_split" in js and "not from the root-cause changes" in js


def test_harness_numbers_are_this_repos_side_of_the_comparison_table(overview: dict) -> None:
    text = read(trace.HARNESS_PATH).split(trace.HARNESS_TABLE, 1)[1]
    h = overview["harness"]
    assert h["total"] == h["rows"][-1] and h["total"]["milestone"].endswith("total")
    for row in h["rows"]:
        line = next(ln for ln in text.splitlines() if ln.startswith(f"| {row['milestone']} |"))
        for value in row["cells"].values():
            assert f" · {value} |" in line, (row["milestone"], value)


def test_figures_still_to_be_supplied_are_kept_as_written(overview: dict) -> None:
    cells = [v for r in overview["harness"]["rows"] for v in r["cells"].values()]
    pending = [v for v in cells if "supplies" in v or "to log" in v]
    in_doc = "architect supplies" in read(trace.HARNESS_PATH).split(trace.HARNESS_TABLE, 1)[1]
    assert bool(pending) == in_doc


def test_a_gate_is_signed_off_only_where_its_decision_record_exists(overview: dict) -> None:
    gates = overview["harness"]["gates"]
    assert gates  # not vacuous
    for g in gates:
        record = REPO / "decisions" / f"gate-{g['gate'].split()[-1]}.md"
        assert g["signed_off"] == record.is_file(), g["gate"]
        assert g["record"] == (f"decisions/{record.name}" if record.is_file() else None)
    design = read(trace.HARNESS_DESIGN_PATH)
    human = next(ln for ln in design.splitlines() if ln.startswith("**Human:**"))
    assert [g["gate"] for g in gates] == list(dict.fromkeys(re.findall(r"Gate \d+", human)))


def test_architect_gates_follow_the_decision_records(tmp_path: Path) -> None:
    design = tmp_path / "design.md"
    design.write_text("**Human:** Gate 1, Gate 2, Gate 3, and other items.\n", encoding="utf-8")
    assert [g["signed_off"] for g in trace.architect_gates(design, tmp_path)] == [False, False, False]
    (tmp_path / "gate-1.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "gate-3.md").write_text("x\n", encoding="utf-8")
    assert [g["signed_off"] for g in trace.architect_gates(design, tmp_path)] == [True, False, True]


def test_page_claims_sign_off_only_from_the_data() -> None:
    """Who signed off is read from overview.json's gates, never asserted for every gate."""
    js = read(JS)
    assert "o.harness.gates" in js and "signed_off" in js
    for phrase in (r"signed off at (each|every|all)", r"at (each|every) gate", r"all (the )?gates"):
        assert not re.search(phrase, js + read(PAGE), flags=re.IGNORECASE), phrase


def test_page_says_a_grounding_failure_is_flagged_not_blocked() -> None:
    """Matches the README: a packet that fails grounding still reaches the pharmacist, with a banner."""
    js = read(JS)
    assert "still reaches the pharmacist" in read(REPO / "README.md")
    assert "still reaches the " in js and "flagged" in js
    for phrase in (r"before anyone reads", r"never reaches", r"is blocked", r"blocks the packet"):
        assert not re.search(phrase, js, flags=re.IGNORECASE), phrase


def test_test_split_misses_are_located(overview: dict) -> None:
    missed = overview["results"]["agent_missed"]
    recall = next(m for m in overview["results"]["metrics"] if m["metric"] == "Scope recall (patients)")["agent"]
    assert missed["patients"] == recall["n"] - recall["k"]
    assert bool(missed["scenarios"]) == bool(missed["patients"])


def test_an_added_prose_section_does_not_change_the_harness_numbers(tmp_path: Path) -> None:
    text = read(trace.HARNESS_PATH)
    copy = tmp_path / "HARNESS.md"
    copy.write_text(text + "\n## After Gate 3\nA note with numbers: 12 issues, 3 gates, $4.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
                    encoding="utf-8")
    before, after = trace.harness_numbers(trace.HARNESS_PATH), trace.harness_numbers(copy)
    assert {k: v for k, v in before.items() if k != "file"} == {k: v for k, v in after.items() if k != "file"}


# --- page: every figure comes from overview.json ----------------------------------------------------------------------


def _scan(src: str, i: int, out: list[str], stop: str | None) -> int:
    """Collect JS string literals and the static parts of template literals (code inside ${...} is scanned too)."""
    depth = 0
    while i < len(src):
        c = src[i]
        if src.startswith("//", i):
            end = src.find("\n", i)
            i = len(src) if end < 0 else end
            continue
        if src.startswith("/*", i):
            i = src.index("*/", i) + 2
            continue
        if c in "'\"`":
            j, buf = i + 1, []
            while src[j] != c:
                if src[j] == "\\":
                    buf.append(src[j:j + 2])
                    j += 2
                elif c == "`" and src.startswith("${", j):
                    out.append("".join(buf))
                    buf = []
                    j = _scan(src, j + 2, out, "}")
                else:
                    buf.append(src[j])
                    j += 1
            out.append("".join(buf))
            i = j + 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if stop == "}" and depth == 0:
                return i + 1
            depth -= 1
        i += 1
    return i


def js_strings(js: str) -> list[str]:
    out: list[str] = []
    _scan(js, 0, out, None)
    return out


def html_strings(html: str) -> list[str]:
    """Visible text and text-bearing attributes, without scripts, styles and comments."""
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.DOTALL)
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    out = re.findall(r'\b(?:aria-label|title|alt|placeholder)="([^"]*)"', html)
    out += re.findall(r'<meta name="description" content="([^"]*)"', html)
    return out + [t for t in re.split(r"<[^>]*>", html) if t.strip()]


def digit_claims(html: str, js: str, css: str = "") -> list[str]:
    """Every piece of page text with a digit that isn't structural. Empty means every figure comes from the data."""
    texts = html_strings(html) + js_strings(js) + re.findall(r'content:\s*"([^"]*)"', css)
    found = []
    for t in texts:
        stripped = t
        for pattern in ALLOWED_DIGIT_TEXT:
            stripped = re.sub(pattern, " ", stripped)
        if re.search(r"\d", stripped):
            found.append(t.strip())
    return found


def test_page_types_no_figure_by_hand() -> None:
    assert digit_claims(read(PAGE), read(JS), read(CSS)) == []


@pytest.mark.parametrize("where, planted", [
    ("html", "<p>The agent saves 40 hours a week.</p>"),
    ("html", '<button type="button" aria-label="Top 3 results">x</button>'),
    ("js", 'const claim = "97% accurate";'),
    ("js", "const line = `Found ${n} of 12 patients`;"),
    ("js", "const tile = { val: 'S-008' };"),
])
def test_digit_check_catches_a_planted_figure(where: str, planted: str) -> None:
    html, js = read(PAGE), read(JS)
    if where == "html":
        html = html.replace("</main>", planted + "</main>")
    else:
        js += "\n" + planted + "\n"
    assert digit_claims(html, js)


def test_digit_check_allows_only_structural_text() -> None:
    js = 'const a = "each line is its 95% interval"; const b = `Gate ${g}`; const c = "Demo 1: intake"; ' \
         "const d = `${x} // not a comment`; // a comment with 42\n"
    assert digit_claims("<p>ok</p>", js) == []


def test_js_string_scanner_reads_templates_and_skips_comments() -> None:
    js = "/* 1 */ const a = 'x'; // 2\nconst b = `p ${f(\"q\", `r ${s}`)} t`;"
    assert js_strings(js) == ["x", "p ", "q", "r ", "", " t"]


def test_page_reads_only_overview_json() -> None:
    js = read(JS)
    fetches = [part.split(")")[0] for part in js.split("fetch(")[1:]]
    assert fetches == ['"overview.json"']
    for section in ("investigation", "results", "variance", "label_corrections", "harness"):
        assert f"o.{section}" in js, section


# --- page: plain stack, no external request, nothing written ---------------------------------------------------------


def external_urls(*texts: str) -> list[str]:
    urls = [u for t in texts for u in re.findall(r"https?://[^\s\"'`<>)]+", t)]
    return [u for u in urls if not u.startswith(ALLOWED_URL_PREFIXES)]


def page_problems(html: str, js: str, css: str) -> list[str]:
    found = [f"external: {u}" for u in external_urls(html, js, css)]
    found += [m for m in WRITE_MARKERS if m in js or m in html]
    for tag in re.findall(r"<button\b[^>]*>", js + html):
        if 'type="button"' not in tag:
            found.append(f"button without type=button: {tag}")
    if re.search(r"<form\b", js + html, re.IGNORECASE):
        found.append("<form>")
    found += [f"css: {m}" for m in ("@import", "@font-face", "url(") if m in css]
    found += [f"resource: {r}" for r in re.findall(r'<(?:script|link)\b[^>]*(?:src|href)="([^"]+)"', html)
              if r not in ("style.css", "how-it-works.css", "how-it-works.js", "data:,")]
    return found


def test_page_is_plain_and_self_contained() -> None:
    assert page_problems(read(PAGE), read(JS), read(CSS)) == []
    html = read(PAGE)
    for ref in ('href="style.css"', 'href="how-it-works.css"', 'src="how-it-works.js"'):
        assert ref in html, ref


@pytest.mark.parametrize("where, planted", [
    ("html", '<script src="https://cdn.example.org/lib.js"></script>'),
    ("html", '<link rel="stylesheet" href="https://fonts.example.com/css">'),
    ("css", "@import 'https://fonts.example.com/x.css';"),
    ("css", "@font-face { font-family: X; src: url(x.woff2); }"),
    ("js", 'fetch("https://analytics.example.org/hit")'),
    ("js", "localStorage.setItem('pick', p)"),
    ("js", "`<button class=\"btn\">Recall</button>`"),
])
def test_plain_stack_check_catches_planted_problems(where: str, planted: str) -> None:
    html, js, css = read(PAGE), read(JS), read(CSS)
    if where == "html":
        html = html.replace("</head>", planted + "</head>")
    elif where == "css":
        css += "\n" + planted
    else:
        js += "\n" + planted
    assert page_problems(html, js, css)


# --- page: honesty, links, accessibility -----------------------------------------------------------------------------


def test_page_carries_the_honesty_lines() -> None:
    html = read(PAGE)
    for line in (CREDIT, "Synthetic data", "Not for clinical or regulatory use.",
                 "The agent proposes; a quality pharmacist decides.", f'href="{DEMO1}"'):
        assert line in html, line


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_page_claims_no_validation_or_production_use(pattern: str) -> None:
    for path in (PAGE, JS):
        assert not re.search(pattern, read(path), flags=re.IGNORECASE), path.name


def header(html: str) -> str:
    return html.split("<header", 1)[1].split("</header>", 1)[0]


def test_replay_viewer_and_walkthrough_link_each_other() -> None:
    assert 'href="how-it-works.html"' in header(read(VIEWER / "index.html"))
    assert 'href="index.html"' in header(read(PAGE))


def test_readme_links_the_walkthrough_near_the_top() -> None:
    top = read(REPO / "README.md").split("\n## ", 1)[0]
    assert f"({PAGES_URL})" in top


def test_page_honours_reduced_motion() -> None:
    assert "prefers-reduced-motion: reduce" in read(CSS)
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in read(JS)


def test_every_svg_has_a_title_and_description() -> None:
    js = read(JS)
    svg_lines = [ln for ln in js.splitlines() if "<svg" in ln]
    assert len(svg_lines) == 1  # one helper builds every drawing
    helper = js[js.index("const svg = "):].split(";\n", 1)[0]
    assert "<title" in helper and "<desc" in helper and "aria-labelledby" in helper and 'role="img"' in helper
    steps = len(re.findall(r'^    key: "', js, flags=re.MULTILINE))
    assert steps and len(re.findall(r"return svg\(", js)) == steps  # one drawing per step


def test_controls_are_labelled_buttons_and_each_step_has_the_detail_toggle() -> None:
    html, js = read(PAGE), read(JS)
    for control in ("back", "play", "next"):
        tag = re.search(rf'<button\b[^>]*id="{control}"[^>]*>', html)
        assert tag and "aria-label=" in tag.group(0), control
    assert "<summary>Show the technical detail</summary>" in js
    assert "ArrowLeft" in js and "ArrowRight" in js and "Space" in js
