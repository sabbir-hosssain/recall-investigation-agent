"""JSONL → in-memory SQLite store (src/recall/store.py). Uses the hand-built graph in tests/fixtures/mini/."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from recall import schema as s
from recall.store import Store, StoreLoadError

MINI = Path(__file__).parent / "fixtures" / "mini"


def _lines(name: str) -> list[dict]:
    return [json.loads(line) for line in (MINI / name).read_text().splitlines() if line.strip()]


@pytest.fixture()
def store() -> Store:
    return Store.from_dir(MINI)


@pytest.fixture()
def mini_copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(MINI, tmp_path / "mini"))


def test_fixture_dir_holds_exactly_the_universe_files() -> None:
    assert sorted(p.name for p in MINI.glob("*.jsonl")) == sorted(s.UNIVERSE_FILES)


@pytest.mark.parametrize("name", list(s.UNIVERSE_FILES))
def test_every_universe_file_is_loaded_and_validated(store: Store, name: str) -> None:
    model = s.UNIVERSE_FILES[name]
    expected = [model.model_validate(rec) for rec in _lines(name)]
    table = name.removesuffix(".jsonl")
    assert store.count(table) == len(expected)
    for rec in expected:
        got = store.get(table, getattr(rec, store.primary_key(table)))
        assert got == rec
        assert type(got) is model


def test_unknown_id_returns_none(store: Store) -> None:
    assert store.get("lots", "LOT-9999") is None


def test_unknown_table_is_rejected(store: Store) -> None:
    with pytest.raises(KeyError):
        store.get("prescribers", "X")


def test_select_returns_models_sorted_by_primary_key(store: Store) -> None:
    lots = store.select("lots", "ingredient = ?", ("lidocaine",))
    assert [lot.lot_id for lot in lots] == ["LOT-0001", "LOT-0003"]
    assert all(isinstance(lot, s.IngredientLot) for lot in lots)


def test_batches_using_lots_follows_the_batch_lot_links(store: Store) -> None:
    assert store.batch_ids_using_lots(["LOT-0001"]) == ["B-00001", "B-00002"]
    assert store.batch_ids_using_lots(["LOT-0002"]) == ["B-00001", "B-00003", "B-00004"]
    assert store.batch_ids_using_lots(["LOT-9999"]) == []
    assert store.batch_ids_using_lots([]) == []


def test_store_is_read_only_after_load(store: Store) -> None:
    with pytest.raises(sqlite3.OperationalError):
        store.query("DELETE FROM lots")
    assert store.count("lots") == len(_lines("lots.jsonl"))


def test_invalid_record_fails_naming_file_and_line(mini_copy: Path) -> None:
    lines = (mini_copy / "lots.jsonl").read_text().splitlines()
    bad = json.loads(lines[1])
    bad["lot_id"] = "LOT-2"  # wrong ID format
    lines[1] = json.dumps(bad)
    (mini_copy / "lots.jsonl").write_text("\n".join(lines) + "\n")
    with pytest.raises(StoreLoadError, match=r"lots\.jsonl:2"):
        Store.from_dir(mini_copy)


def test_unknown_key_is_rejected(mini_copy: Path) -> None:
    rec = _lines("sites.jsonl")[0] | {"manager": "someone"}
    (mini_copy / "sites.jsonl").write_text(json.dumps(rec) + "\n")
    with pytest.raises(StoreLoadError, match=r"sites\.jsonl:1"):
        Store.from_dir(mini_copy)


def test_malformed_json_fails_naming_file_and_line(mini_copy: Path) -> None:
    (mini_copy / "rooms.jsonl").write_text((mini_copy / "rooms.jsonl").read_text() + "{not json\n")
    with pytest.raises(StoreLoadError, match=r"rooms\.jsonl:3"):
        Store.from_dir(mini_copy)


def test_duplicate_id_is_rejected(mini_copy: Path) -> None:
    first = (mini_copy / "patients.jsonl").read_text().splitlines()[0]
    (mini_copy / "patients.jsonl").write_text((mini_copy / "patients.jsonl").read_text() + first + "\n")
    with pytest.raises(StoreLoadError, match="PT-0001"):
        Store.from_dir(mini_copy)


def test_missing_file_is_an_error(mini_copy: Path) -> None:
    (mini_copy / "alerts.jsonl").unlink()
    with pytest.raises(StoreLoadError, match=r"alerts\.jsonl"):
        Store.from_dir(mini_copy)


def test_empty_file_and_blank_lines_are_fine(mini_copy: Path) -> None:
    (mini_copy / "alerts.jsonl").write_text("")
    (mini_copy / "sites.jsonl").write_text("\n" + (mini_copy / "sites.jsonl").read_text() + "\n\n")
    st = Store.from_dir(mini_copy)
    assert st.count("alerts") == 0
    assert st.count("sites") == len(_lines("sites.jsonl"))


def test_two_stores_are_independent(mini_copy: Path) -> None:
    a = Store.from_dir(MINI)
    (mini_copy / "env_readings.jsonl").write_text("")
    b = Store.from_dir(mini_copy)
    assert a.count("env_readings") == len(_lines("env_readings.jsonl"))
    assert b.count("env_readings") == 0
