"""The shared fictional formula library copied from compound-intake-demo (data/formulas/)."""

from pathlib import Path

import yaml

FORMULAS = Path(__file__).resolve().parents[1] / "data/formulas"


def test_fifteen_illustrative_formulas_named_by_id() -> None:
    files = sorted(FORMULAS.glob("SHF-*.yaml"))
    assert [f.stem for f in files] == [f"SHF-{i:03d}" for i in range(1, 16)]
    for f in files:
        doc = yaml.safe_load(f.read_text())
        assert doc["formula_id"] == f.stem
        assert doc["illustrative"] is True


def test_every_formula_ingredient_is_in_the_master() -> None:
    master = yaml.safe_load((FORMULAS / "ingredient_master.yaml").read_text())
    assert master["illustrative"] is True
    names = {i["name"] for i in master["ingredients"]}
    for f in FORMULAS.glob("SHF-*.yaml"):
        for ing in yaml.safe_load(f.read_text())["ingredients"]:
            assert ing["name"] in names, f"{f.name}: {ing['name']}"
