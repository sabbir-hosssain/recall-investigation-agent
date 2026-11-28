"""S3.2: `recall investigate <scenario>` prints the code-assembled packet with patient names joined for display.

It runs in REPLAY from the committed recordings, so it works from a fresh clone with no API key. Names reach the
output only through `recall.names` (CLAUDE.md invariant 4).
"""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from recall import names, trace
from recall.adapters import anthropic_client
from recall.cli import main
from recall.packet import Packet
from recall.store import Store

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "recall"


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(REPO / "data" / "universe")


@pytest.fixture()
def no_live(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building a live client fails the test: investigate must never reach the network."""
    def refuse(**_: object) -> None:
        raise AssertionError("a live model client was built")
    monkeypatch.setattr(anthropic_client, "_make_live_client", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def _replay_packet(scenario_id: str, store: Store) -> Packet:
    spec = trace.load_showcase(ids=(scenario_id,))[0]
    data = trace.build_trace(spec, client=anthropic_client.ModelClient(mode=anthropic_client.Mode.REPLAY),
                             store=store)
    return Packet.model_validate(data["packet"])


@pytest.mark.parametrize("scenario_id", trace.SHOWCASE)
def test_investigate_prints_the_packet_with_names(scenario_id: str, store: Store, no_live: None,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["investigate", scenario_id]) == 0
    out = capsys.readouterr().out
    packet = _replay_packet(scenario_id, store)
    assert scenario_id in out and "REPLAY" in out
    assert packet.status.value in out
    assert packet.submission is not None
    assert packet.submission.recommended_action.action.value in out
    for lot in packet.affected.lot_ids:
        assert lot in out
    joined = names.patient_names(store, packet.affected.patient_ids)
    assert joined
    for pid, name in joined.items():
        line = next(line for line in out.splitlines() if pid in line and name in line)
        assert line  # each affected patient is shown on one line with its own name


def test_investigate_ignores_a_live_mode_setting(monkeypatch: pytest.MonkeyPatch, no_live: None,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("RECALL_MODE", "live")
    assert main(["investigate", trace.SHOWCASE[0]]) == 0
    assert "REPLAY" in capsys.readouterr().out


def test_names_come_only_from_the_names_module(monkeypatch: pytest.MonkeyPatch, store: Store, no_live: None,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    real = names.patient_names

    def marked(s: Store, ids: object) -> dict[str, str]:
        return {pid: f"NAMES-MODULE-{pid}" for pid in real(s, ids)}

    monkeypatch.setattr(names, "patient_names", marked)
    monkeypatch.setattr(trace, "patient_names", marked)  # trace.py binds the function at import
    scenario_id = trace.SHOWCASE[1]
    assert main(["investigate", scenario_id]) == 0
    out = capsys.readouterr().out
    packet = _replay_packet(scenario_id, store)
    for pid, name in real(store, packet.affected.patient_ids).items():
        assert f"NAMES-MODULE-{pid}" in out
        assert name not in out


def test_cli_never_reads_patient_records_itself() -> None:
    source = (SRC / "cli.py").read_text(encoding="utf-8")
    assert not re.search(r"\bPatient\b", source)  # the record model; names.py alone uses it
    assert 'get("patients"' not in source and "patients.jsonl" not in source  # no direct patient-table read


def test_only_names_module_imports_the_patient_model() -> None:
    importers = []
    for path in sorted(SRC.rglob("*.py")):
        if path.name in {"schema.py", "names.py"}:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and any(a.name == "Patient" for a in node.names):
                importers.append(path.name)
    assert importers == []


def test_investigate_unknown_scenario_is_an_error(no_live: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["investigate", "S-999"]) == 1
    err = capsys.readouterr().err
    assert "S-999" in err


def test_investigate_works_from_a_fresh_shell_with_no_key(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"ANTHROPIC_API_KEY", "RECALL_MODE"}}
    proc = subprocess.run([sys.executable, "-m", "recall.cli", "investigate", trace.SHOWCASE[2]],
                          check=False, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert trace.SHOWCASE[2] in proc.stdout and "REPLAY" in proc.stdout
