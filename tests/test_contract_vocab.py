"""Scenario labels use the frozen vocabularies in schema.py (SPEC §8 root-cause codes, SPEC §7 actions)."""

from pathlib import Path

import pytest
import yaml

from recall.schema import RecommendedActionCode, RootCause

SCENARIOS = sorted((Path(__file__).resolve().parents[1] / "data" / "scenarios").glob("*.yaml"))


def test_there_are_scenarios_to_check() -> None:
    assert SCENARIOS


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_root_cause_and_actions_come_from_the_vocabularies(path: Path) -> None:
    spec = yaml.safe_load(path.read_text())
    assert spec["expected_root_cause"] in {c.value for c in RootCause}
    assert spec["acceptable_actions"]
    assert set(spec["acceptable_actions"]) <= {a.value for a in RecommendedActionCode}


def test_spec_table_lists_exactly_the_schema_codes() -> None:
    spec = (Path(__file__).resolve().parents[1] / "docs" / "SPEC.md").read_text()
    table = spec.split("**Root-cause codes**", 1)[1].split("\n## ", 1)[0]
    listed = {line.split("`")[1] for line in table.splitlines() if line.startswith("| `")}
    assert listed == {c.value for c in RootCause}
