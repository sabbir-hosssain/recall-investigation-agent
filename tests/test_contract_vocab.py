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


ASSAY_RANGE = (95.0, 105.0)  # SPEC §8: a fictional demo convention, not a clinical limit


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_lot_level_labels_follow_the_spec_evidence_rule(path: Path) -> None:
    """SPEC §8 (Gate 2): potency, identity and supplier_nonconformance labels follow the lots' recorded CoA values."""
    spec = yaml.safe_load(path.read_text())
    lots = {lot["lot_id"]: lot for lot in spec.get("lots", [])}
    traced = [lots[i] for i in spec["expected_lots_traced"] if i in lots]
    out_of_range = any(not ASSAY_RANGE[0] <= lot["assay_pct"] <= ASSAY_RANGE[1] for lot in traced)
    failed_identity = any(lot.get("identity_pass", True) is False for lot in traced)
    match spec["expected_root_cause"]:
        case "ingredient_potency":
            assert out_of_range
        case "ingredient_identity":
            assert failed_identity
        case "supplier_nonconformance":
            assert spec["trigger"]["kind"] == "alert" and traced
            assert not out_of_range and not failed_identity
