"""Viewer traces and the static viewer (S3.3; SPEC §12).

The drift test regenerates every trace in REPLAY and compares it byte for byte with the committed copy in
viewer/traces, so the viewer can't show a run the code no longer produces. Fix a failure by running `make traces`
and committing the result, never by editing the JSON or this test.

The viewer checks are static: the page may read its own trace files and nothing else, and has no path by which a
simulated decision could be written or sent anywhere. Each check is shown to catch a planted violation.
"""

import ast
import json
import re
from pathlib import Path

import pytest

from recall import trace
from recall.adapters import anthropic_client
from recall.adapters.anthropic_client import Mode, ModelClient
from recall.cli import main
from recall.grounding import GroundingCode, check_grounding
from recall.names import patient_names
from recall.schema import SubmitPacket
from recall.store import Store

REPO = Path(__file__).resolve().parents[1]
VIEWER = REPO / "viewer"
TRACES = VIEWER / "traces"
CREDIT = "Prototyped by Sabbir Hossain with AI coding assistants (Claude) under an architect-defined harness."
STORIES = ["vague_alert", "complaint_to_lot", "red_herring", "adversarial"]  # SPEC §12, in viewer order
ALLOWED_FETCHES = ['"traces/index.json"', "`traces/${s.file}`"]


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(REPO / "data" / "universe")


@pytest.fixture(scope="module")
def rendered(store: Store) -> dict[str, str]:
    return trace.render_all(client=ModelClient(mode=Mode.REPLAY), store=store)


@pytest.fixture(scope="module")
def traces(rendered: dict[str, str]) -> dict[str, dict]:
    return {name: json.loads(text) for name, text in rendered.items() if name != trace.INDEX}


# --- drift -----------------------------------------------------------------------------------------------------------


def test_committed_traces_match_a_fresh_replay_export(rendered: dict[str, str]) -> None:
    assert trace.diff(TRACES, rendered) == [], "viewer/traces is out of date: run `make traces` and commit"


def test_export_is_deterministic(rendered: dict[str, str], store: Store) -> None:
    assert trace.render_all(client=ModelClient(mode=Mode.REPLAY), store=store) == rendered


def test_diff_reports_any_changed_missing_or_extra_file(tmp_path: Path, rendered: dict[str, str]) -> None:
    trace.write_all(tmp_path, rendered)
    assert trace.diff(tmp_path, rendered) == []
    victim = min(n for n in rendered if n != trace.INDEX)
    path = tmp_path / victim
    path.write_text(path.read_text(encoding="utf-8").replace('"', "'", 1), encoding="utf-8")  # one character
    assert trace.diff(tmp_path, rendered) == [f"drifted: {victim}"]
    path.unlink()
    (tmp_path / "stale.json").write_text("{}\n", encoding="utf-8")
    assert trace.diff(tmp_path, rendered) == [f"missing: {victim}", "unexpected: stale.json"]
    assert trace.diff(tmp_path / "absent", rendered) == [f"missing: {n}" for n in sorted(rendered)]


def test_trace_check_command_fails_on_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECALL_MODE", "replay")
    out = tmp_path / "traces"
    assert main(["trace", "--out", str(out)]) == 0
    assert main(["trace", "--out", str(out), "--check"]) == 0
    index = out / trace.INDEX
    index.write_text(index.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert main(["trace", "--out", str(out), "--check"]) == 1


def test_trace_command_writes_only_the_out_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECALL_MODE", "replay")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out"
    (out).mkdir()
    (out / "old.json").write_text("{}\n", encoding="utf-8")
    assert main(["trace", "--out", str(out)]) == 0
    written = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    expected = sorted(f"out/{trace.file_name(i)}" for i in trace.SHOWCASE) + [f"out/{trace.INDEX}"]
    assert written == sorted(expected)


def test_export_never_calls_a_live_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`recall trace` replays recordings even when RECALL_MODE asks for LIVE; a live client is never built."""

    def refuse(**_: object) -> None:
        raise AssertionError("trace export built a live client")

    monkeypatch.setattr(anthropic_client, "_make_live_client", refuse)
    monkeypatch.setenv("RECALL_MODE", "live")
    assert main(["trace", "--out", str(tmp_path)]) == 0


# --- content ---------------------------------------------------------------------------------------------------------


def test_index_lists_the_four_showcase_stories_in_order(rendered: dict[str, str]) -> None:
    index = json.loads(rendered[trace.INDEX])
    assert index["mode"] == "REPLAY"
    assert [s["category"] for s in index["scenarios"]] == STORIES
    assert [s["file"] for s in index["scenarios"]] == [trace.file_name(i) for i in trace.SHOWCASE]
    assert set(rendered) == {s["file"] for s in index["scenarios"]} | {trace.INDEX}


def test_viewer_shows_the_same_scenarios_as_the_demo_fixtures() -> None:
    """The viewer and `make demo` tell the same four stories (S3.5 fixtures in data/demo/)."""
    fixtures = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((REPO / "data" / "demo").glob("*.json"))]
    assert fixtures  # not vacuous
    assert [f["scenario_id"] for f in fixtures] == list(trace.SHOWCASE)


def test_traces_are_marked_replay_and_synthetic(traces: dict[str, dict]) -> None:
    for name, data in traces.items():
        assert (data["mode"], data["synthetic"], data["trace_version"]) == ("REPLAY", True, trace.TRACE_VERSION), name


def test_patient_table_is_the_code_attached_scope(traces: dict[str, dict], store: Store) -> None:
    for name, data in traces.items():
        affected = data["packet"]["affected"]
        rows = data["patients"]
        assert [r["patient_id"] for r in rows] == affected["patient_ids"], name
        assert {r["patient_id"]: r["name"] for r in rows} == patient_names(store, affected["patient_ids"]), name
        shown = sorted(d["dispense_id"] for r in rows for d in r["dispenses"])
        assert shown == affected["dispense_ids"], name


def test_names_appear_only_in_the_patient_table(traces: dict[str, dict]) -> None:
    """The agent's trajectory and packet carry IDs only; names are joined at export, beside them."""
    seen_any = False
    for name, data in traces.items():
        names = {r["name"] for r in data["patients"]}
        seen_any |= bool(names)
        rest = json.dumps({k: v for k, v in data.items() if k != "patients"}, ensure_ascii=False)
        for patient_name in names:
            assert patient_name not in rest, name
    assert seen_any  # not vacuous


def test_every_citation_points_at_a_call_in_the_timeline(traces: dict[str, dict]) -> None:
    for name, data in traces.items():
        calls = {c["call_id"] for c in data["packet"]["trajectory"]}
        s = data["packet"]["submission"]
        cited = set(s["summary_citations"]) | set(s["recommended_action"]["citations"])
        for h in s["hypotheses"]:
            cited |= set(h["evidence"]) | set(h["counter_evidence"])
        cited |= {n["citation"] for n in s["numeric_claims"]}
        for q in s["open_questions"]:
            cited |= set(q["citations"])
        assert cited and cited <= calls, name


def test_traces_carry_no_personal_paths(rendered: dict[str, str]) -> None:
    for name, text in rendered.items():
        assert "/Users/" not in text and "/home/" not in text, name


def test_trace_module_has_no_write_path_to_decisions_or_audit() -> None:
    tree = ast.parse(Path(trace.__file__).read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not imported & {"recall.audit", "recall.decision", "sqlite3"}


# --- viewer: simulated decisions write nothing -----------------------------------------------------------------------

WRITE_MARKERS = ("XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "localStorage", "sessionStorage",
                 "indexedDB", "document.cookie", "postMessage", "window.open", "caches.", "serviceWorker",
                 "api.anthropic", ".submit(")


def write_paths(js: str, html: str) -> list[str]:
    """Every way the page could write or send something. Empty means none."""
    found = [m for m in WRITE_MARKERS if m in js or m in html]
    fetches = [part.split(")")[0] for part in js.split("fetch(")[1:]]
    found += [f"fetch({f})" for f in fetches if f not in ALLOWED_FETCHES]
    if re.search(r"<form\b", js + html, re.IGNORECASE):
        found.append("<form>")
    for tag in re.findall(r"<button\b[^>]*>", js + html):
        if 'type="button"' not in tag:
            found.append(f"button without type=button: {tag}")
    for src in re.findall(r"<(?:script|link)\b[^>]*(?:src|href)=\"(https?:[^\"]+)\"", html):
        found.append(f"external resource: {src}")
    return found


def test_viewer_has_no_write_or_send_path() -> None:
    js = (VIEWER / "app.js").read_text(encoding="utf-8")
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert write_paths(js, html) == []
    fetches = [part.split(")")[0] for part in js.split("fetch(")[1:]]
    assert fetches == ALLOWED_FETCHES  # reads its own traces, with no options (so no POST)
    assert "data-action" in js  # the decision buttons exist


@pytest.mark.parametrize("planted", [
    'fetch("https://example.org/decide", {method: "POST"})',
    "localStorage.setItem('decision', pick)",
    "navigator.sendBeacon('/log', pick)",
    "new XMLHttpRequest()",
    "document.cookie = 'd=1'",
    '`<form action="/x"><button>Go</button></form>`',
    '`<button class="btn">Recall</button>`',
])
def test_write_path_check_catches_planted_writes(planted: str) -> None:
    js = (VIEWER / "app.js").read_text(encoding="utf-8") + "\n" + planted + "\n"
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert write_paths(js, html)


def test_write_path_check_catches_external_scripts() -> None:
    html = (VIEWER / "index.html").read_text(encoding="utf-8").replace(
        '<script src="app.js"', '<script src="https://cdn.example.org/x.js"></script><script src="app.js"')
    assert write_paths((VIEWER / "app.js").read_text(encoding="utf-8"), html)


# --- viewer: honesty lines -------------------------------------------------------------------------------------------


def test_viewer_carries_the_honesty_lines() -> None:
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    for line in (
        CREDIT,
        "Synthetic data",
        "Not for clinical or regulatory use",
        "The agent proposes; a quality pharmacist decides.",
        "simulated and saved nowhere",
        "https://sabbir-hosssain.github.io/compound-intake-demo/",
    ):
        assert line in html, line


def test_viewer_links_demo_1_from_the_header() -> None:
    """S3.4: the sibling demo is one click away at the top of the page, not only in the footer."""
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    header = html.split("<header", 1)[1].split("</header>", 1)[0]
    assert 'href="https://sabbir-hosssain.github.io/compound-intake-demo/"' in header


# --- viewer: citations and grounding panel (S3.4) --------------------------------------------------------------------


def js_object_keys(js: str, name: str) -> set[str]:
    """Keys of a `const NAME = { key: ..., ... };` literal in app.js."""
    match = re.search(rf"const {name} = \{{(.*?)\n\}};", js, re.DOTALL)
    assert match, f"{name} not found in app.js"
    return set(re.findall(r"^\s*(\w+):", match.group(1), re.MULTILINE))


def location_root(location: str) -> str:
    """'hypotheses[0].evidence' -> 'hypotheses' (the packet field a grounding issue is about)."""
    return re.sub(r"\[\d+\]$", "", location.split(".", 1)[0])


def test_grounding_panel_links_every_issue_location_to_a_claim(traces: dict[str, dict]) -> None:
    """Whatever the checker can complain about, the panel can link to the claim it's about.

    Each showcase packet is re-checked against no outputs and no traces, so every citation, ID, number and scope
    trace raises an issue; the root of each issue's location must be one the viewer maps to a claim anchor.
    """
    roots = js_object_keys((VIEWER / "app.js").read_text(encoding="utf-8"), "CLAIM_ROOTS")
    seen: set[str] = set()
    for data in traces.values():
        packet = SubmitPacket.model_validate(data["packet"]["submission"])
        seen |= {location_root(i.location) for i in check_grounding(packet, {}, set()).issues}
    assert seen <= roots
    assert {"summary_citations", "hypotheses", "recommended_action", "numeric_claims", "scope_trace_ids"} <= seen


def test_claim_roots_are_packet_fields() -> None:
    roots = js_object_keys((VIEWER / "app.js").read_text(encoding="utf-8"), "CLAIM_ROOTS")
    assert roots and roots <= set(SubmitPacket.model_fields)


def test_grounding_panel_explains_every_check() -> None:
    """Every grounding check the code runs has a plain-language line in the panel, and nothing else does."""
    checks = js_object_keys((VIEWER / "app.js").read_text(encoding="utf-8"), "CHECKS")
    assert checks == {code.value for code in GroundingCode}


def test_viewer_files_reference_each_other() -> None:
    html = (VIEWER / "index.html").read_text(encoding="utf-8")
    assert 'href="style.css"' in html and 'src="app.js"' in html
    for name in ("app.js", "style.css", "index.html"):
        assert (VIEWER / name).is_file(), name
