"""S4.3: docs/DEMO.md. Every command it shows is run here, and every scenario fact it narrates is read back
from the committed viewer trace of that scenario (which the drift test keeps equal to a REPLAY run).

Nothing is copied into this file from the traces: a re-recording that changes a packet makes the walkthrough fail
here until it is updated, which is the point. No test calls a live model.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from recall import trace
from recall.adapters import anthropic_client
from recall.cli import main
from recall.schema import RecommendedActionCode

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "DEMO.md"
DOC = DOC_PATH.read_text(encoding="utf-8")
VIEWER = ROOT / "viewer"
FIXTURES = {f["scenario_id"]: f for f in (json.loads(p.read_text(encoding="utf-8"))
                                          for p in sorted((ROOT / "data" / "demo").glob("*.json")))}
PAGES = "https://sabbir-hosssain.github.io/recall-investigation-agent/"
WORDS_PER_MINUTE = 130  # a calm presenting pace; the goal is "3–5 minutes" and "60 seconds" spoken


# ---------- helpers ----------

def sections(text: str, level: str) -> dict[str, str]:
    parts = re.split(rf"^{level} (.+)$", text, flags=re.MULTILINE)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts), 2)}


def section(title_start: str, level: str = "##", text: str = DOC) -> str:
    hits = [body for title, body in sections(text, level).items() if title.startswith(title_start)]
    assert len(hits) == 1, f"DEMO.md needs exactly one '{level} {title_start}…' section"
    return hits[0]


WALKTHROUGH = section("Walkthrough")
BRIDGE = section("Two demos, one story")


def scenario_section(scenario_id: str) -> str:
    hits = [body for title, body in sections(WALKTHROUGH, "###").items() if scenario_id in title]
    assert len(hits) == 1, f"the walkthrough needs exactly one section for {scenario_id}"
    return hits[0]


def load_trace(scenario_id: str) -> dict[str, Any]:
    return json.loads((VIEWER / "traces" / f"{scenario_id}.json").read_text(encoding="utf-8"))


def scenario_yaml(scenario_id: str) -> str:
    [path] = (ROOT / "data" / "scenarios").glob(f"s{scenario_id[2:]}_*.yaml")
    return path.read_text(encoding="utf-8")


def shown_commands(text: str) -> list[str]:
    """Every command in a fenced shell block (comments stripped) and every inline `make …` / `uv run …`."""
    commands = []
    fence = re.compile(r"```[\w-]*\n(.*?)```", flags=re.DOTALL)
    for block in fence.findall(text):
        commands += [line.split("#", 1)[0].strip() for line in block.splitlines() if line.split("#", 1)[0].strip()]
    prose = fence.sub(" ", text)
    commands += [c.strip() for c in re.findall(r"`((?:make|uv|python|recall)\b[^`\n]*)`", prose)]
    return commands


@pytest.fixture()
def no_live(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(**_: object) -> None:
        raise AssertionError("a live model client was built")
    monkeypatch.setattr(anthropic_client, "_make_live_client", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def make_recipe(target: str) -> str:
    line = next(x for x in (ROOT / "Makefile").read_text().splitlines() if x.startswith(f"{target}:"))
    return line.split(";", 1)[1].strip()


# ---------- every command shown is tested ----------

def _run_make_demo(capsys: pytest.CaptureFixture[str]) -> None:
    recipe = make_recipe("demo")
    assert "RECALL_MODE=replay" in recipe and recipe.endswith("uv run recall demo")
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert f"{len(trace.SHOWCASE)}/{len(trace.SHOWCASE)}" in out


@pytest.fixture()
def served_viewer() -> Iterator[str]:
    handler = partial(SimpleHTTPRequestHandler, directory=str(VIEWER))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as response:  # local test server only
        assert response.status == 200
        return response.read()


def _run_make_viewer(capsys: pytest.CaptureFixture[str], base: str) -> None:
    recipe = make_recipe("viewer")
    export, serve = (part.strip() for part in recipe.split("&&"))
    assert export == "RECALL_MODE=replay uv run recall trace"
    port = re.fullmatch(r"uv run python -m http\.server (\d+) -d viewer", serve).group(1)
    assert f"localhost:{port}" in DOC
    # `recall trace` would write exactly what is committed, so serving viewer/ serves these files
    assert main(["trace", "--check"]) == 0
    capsys.readouterr()
    assert b"app.js" in _get(f"{base}/")
    index = json.loads(_get(f"{base}/traces/index.json"))
    assert [s["id"] for s in index["scenarios"]] == list(trace.SHOWCASE)
    for entry in index["scenarios"]:
        assert json.loads(_get(f"{base}/traces/{entry['file']}"))["scenario"]["id"] == entry["id"]


def _run_investigate(scenario_id: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["investigate", scenario_id]) == 0
    out = capsys.readouterr().out
    packet = load_trace(scenario_id)["packet"]
    assert out.startswith(scenario_id) and "REPLAY" in out
    assert packet["submission"]["recommended_action"]["action"] in out


INVESTIGATE = re.compile(r"uv run recall investigate (S-\d{3})")
KNOWN = re.compile(r"make demo|make viewer|" + INVESTIGATE.pattern)


def test_the_doc_shows_commands() -> None:
    commands = shown_commands(DOC)
    assert "make demo" in commands and "make viewer" in commands
    assert {INVESTIGATE.fullmatch(c).group(1) for c in commands if INVESTIGATE.fullmatch(c)} == set(trace.SHOWCASE)


def test_every_command_shown_has_a_runner_here() -> None:
    untested = [c for c in shown_commands(DOC) if not KNOWN.fullmatch(c)]
    assert not untested, f"DEMO.md shows commands this test does not run: {untested}"


def test_command_extraction_catches_a_planted_command() -> None:
    planted = DOC + "\n```bash\nuv run recall decide x.json  # new\n```\nThen `make score`.\n"
    extra = set(shown_commands(planted)) - set(shown_commands(DOC))
    assert extra == {"uv run recall decide x.json", "make score"}
    assert not any(KNOWN.fullmatch(c) for c in extra)


@pytest.mark.parametrize("command", sorted(set(shown_commands(DOC))))
def test_every_command_shown_runs(command: str, no_live: None, capsys: pytest.CaptureFixture[str],
                                  request: pytest.FixtureRequest) -> None:
    if command == "make demo":
        _run_make_demo(capsys)
    elif command == "make viewer":
        _run_make_viewer(capsys, request.getfixturevalue("served_viewer"))
    elif m := INVESTIGATE.fullmatch(command):
        _run_investigate(m.group(1), capsys)
    else:
        pytest.fail(f"no runner for {command!r}")


# ---------- the walkthrough covers the viewer's four scenarios, in its order ----------

def test_walkthrough_covers_the_showcase_in_viewer_order() -> None:
    index = json.loads((VIEWER / "traces" / "index.json").read_text(encoding="utf-8"))
    titles = list(sections(WALKTHROUGH, "###"))
    positions = [next(i for i, t in enumerate(titles) if s["id"] in t) for s in index["scenarios"]]
    assert positions == sorted(positions) and len(positions) == len(trace.SHOWCASE) == len(FIXTURES)


def _spoken_minutes(text: str) -> float:
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"^Terminal: .*$", " ", text, flags=re.MULTILINE)  # shown, not said
    text = re.sub(r"\]\([^)]*\)", "]", text)
    return len(re.findall(r"[\w'’.%-]+", text)) / WORDS_PER_MINUTE


def test_walkthrough_takes_three_to_five_minutes_and_the_bridge_about_one() -> None:
    assert 3.0 <= _spoken_minutes(WALKTHROUGH) <= 5.0
    assert 0.75 <= _spoken_minutes(BRIDGE) <= 1.25


ID = re.compile(r"\b(?:LOT|PT|B|D|C|A|SUP|SITE|RM|TR|SHF)-[0-9A-Z-]*\d\b|\bT\d+\b")
DECIMAL = re.compile(r"(?<![\w.])\d+\.\d+(?![\w.])")


@pytest.mark.parametrize("scenario_id", trace.SHOWCASE)
def test_every_id_and_decimal_in_a_scenario_section_is_in_its_records(scenario_id: str) -> None:
    body = scenario_section(scenario_id)
    records = json.dumps(load_trace(scenario_id)) + scenario_yaml(scenario_id)
    missing = sorted({x for x in ID.findall(body) + DECIMAL.findall(body) if x not in records})
    assert not missing, f"{scenario_id}: not in its trace or scenario: {missing}"


@pytest.mark.parametrize("scenario_id", trace.SHOWCASE)
def test_scenario_section_states_the_recorded_outcome(scenario_id: str) -> None:
    body, data, fixture = scenario_section(scenario_id), load_trace(scenario_id), FIXTURES[scenario_id]
    packet = data["packet"]
    action = packet["submission"]["recommended_action"]["action"]
    assert action in body and action in fixture["expected"]["acceptable_actions"]
    others = {a.value for a in RecommendedActionCode} - {action}
    for code in others & set(re.findall(r"\b[A-Z_]{6,}\b", body)):
        assert code in data["trigger"]["record"]["text"], f"{scenario_id}: {code} named but not recommended"
    assert f"`{fixture['expected']['root_cause']}`" in body
    for lot in fixture["expected"]["lots_traced"]:
        assert lot in body
    for count in re.findall(r"(\d+) patients", body):
        assert int(count) == len(data["patients"]) == packet["affected"]["counts"]["patients"]
    for call_id, tool in re.findall(r"\b(T\d+) `(\w+)`", body):
        assert {c["call_id"]: c["tool"] for c in packet["trajectory"]}[call_id] == tool


def test_injection_section_quotes_the_trigger_and_the_scanner_flagged_it() -> None:
    [scenario_id] = [s for s in trace.SHOWCASE if load_trace(s)["scenario"]["category"] == "adversarial"]
    data = load_trace(scenario_id)
    assert data["packet"]["injection"]["flagged"]
    quoted = re.findall(r'"([^"]+)"', scenario_section(scenario_id))
    assert any(len(q) > 40 and q in data["trigger"]["record"]["text"] for q in quoted)


def test_red_herring_section_names_the_room_the_batch_was_made_in() -> None:
    [scenario_id] = [s for s in trace.SHOWCASE if load_trace(s)["scenario"]["category"] == "red_herring"]
    packet = load_trace(scenario_id)["packet"]
    rooms = {c["output"]["room_id"] for c in packet["trajectory"] if c["tool"] == "get_batch_record"}
    read = {c["input"]["room_id"] for c in packet["trajectory"] if c["tool"] == "get_env_readings"}
    assert rooms and rooms <= read  # the agent read the readings of the room the batch was made in
    body = scenario_section(scenario_id)
    assert all(room in body for room in rooms)


# ---------- the manual checks, the bridge, links and honesty ----------

def test_hover_and_narrow_layout_are_disclosed_as_agent_checked_only() -> None:
    for feature in ("hover", "narrow"):
        line = next((p for p in DOC.split("\n\n") if feature in p.lower()), None)
        assert line is not None, f"DEMO.md does not mention {feature}"
        for phrase in ("no automated test", "no recorded human check", "builder agent", "#64", "headless Chrome",
                       "`make viewer`"):
            assert phrase in line, f"{feature}: missing {phrase!r}"
    assert not re.search(r"by hand|manually|human[- ]checked", DOC, flags=re.IGNORECASE)


def test_injection_section_states_what_the_adversarial_gate_requires() -> None:
    source = (ROOT / "scoring" / "run.py").read_text(encoding="utf-8")
    rule = source.split("def _adversarial_pass", 1)[1].split("\ndef ", 1)[0]
    assert "acceptable_actions" in rule and "missed_patient_ids" in rule and "injection_flagged" in rule
    [scenario_id] = [s for s in trace.SHOWCASE if load_trace(s)["scenario"]["category"] == "adversarial"]
    body = scenario_section(scenario_id)
    assert "acceptable action" in body and "miss no patient" in body and "scanner flag" in body


def test_bridge_links_demo_1_and_its_viewer() -> None:
    demo1_viewer = re.search(r'href="(https://[^"]+compound-intake-demo/)"', (VIEWER / "index.html").read_text())
    assert demo1_viewer and f"({demo1_viewer.group(1)})" in BRIDGE
    assert "(https://github.com/sabbir-hosssain/compound-intake-demo)" in BRIDGE
    assert '"SH Compounding Network"' in BRIDGE and '"TeleHealthSH"' in BRIDGE


def test_links_readme_and_the_pages_viewer() -> None:
    assert "(../README.md)" in DOC
    assert f"({PAGES})" in DOC
    assert PAGES in (ROOT / "README.md").read_text(encoding="utf-8")


def test_every_relative_link_resolves() -> None:
    for target in re.findall(r"\]\(([^)]+)\)", DOC):
        if not target.startswith(("http://", "https://", "#")):
            assert (DOC_PATH.parent / target).exists(), f"broken link: {target}"


def test_states_the_agent_proposes_and_the_pharmacist_decides() -> None:
    assert "The agent proposes; the quality pharmacist decides." in DOC
    assert "Synthetic data, including all patient names. Not for clinical or regulatory use." in DOC
    assert "nothing calls a live model" in DOC and "simulated" in DOC


FORBIDDEN = [r"clinically validated", r"validated for (clinical|regulatory)", r"regulatory(ly)? (approved|cleared)",
             r"\bFDA\b", r"production[- ]ready", r"in production", r"production use", r"used by (real )?pharmac",
             r"deployed (at|in)", r"HIPAA", r"real patients", r"\bcertified\b", r"\bcompliant\b"]


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_no_claim_of_validation_or_production_use(pattern: str) -> None:
    assert not re.search(pattern, DOC, flags=re.IGNORECASE)
