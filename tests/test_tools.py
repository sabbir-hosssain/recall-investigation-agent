"""S1.3 read tools (docs/TOOLS.md): one contract test group per tool, plus the tool registry.

Two stores:
  * `store`: tests/fixtures/mini/ as is (see tests/test_traces.py for its graph).
  * `wide`: a copy of mini with extra lots, env readings and complaints appended in `tmp_path`, so ordering,
    inclusive date bounds, aliases and Convention 8 links can be pinned without editing the shared fixture.
Expected values are re-derivable from the fixture rows written here; nothing is tuned to an implementation.
"""

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from recall import injection, tools
from recall.store import Store
from recall.tools import TraceRegistry, run_tool

ROOT = Path(__file__).resolve().parents[1]
MINI = Path(__file__).parent / "fixtures" / "mini"
DOC = (ROOT / "docs/TOOLS.md").read_text()


def _sections() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for chunk in re.split(r"^### `", DOC, flags=re.MULTILINE)[1:]:
        name = chunk.split("`", 1)[0]
        blocks = dict(re.findall(r"^(Input schema|Example input|Example output)\n```json\n(.*?)\n```", chunk,
                                 flags=re.MULTILINE | re.DOTALL))
        out[name] = {k: json.loads(v) for k, v in blocks.items()}
    return out


SECTIONS = _sections()
READ_TOOLS = [n for n in SECTIONS if n != "submit_packet"]
NEW_TOOLS = ["get_trigger", "find_lots", "get_batch_record", "get_env_readings", "get_coa", "find_related_complaints"]

EXTRA = {
    "lots.jsonl": [
        {"lot_id": "LOT-0005", "ingredient": "lidocaine", "supplier_id": "SUP-A", "received_on": "2026-10-05",
         "expires_on": "2027-10-05", "coa": {"assay_pct": 99.0, "identity_pass": True, "notes": ""},
         "status": "released"},
        {"lot_id": "LOT-0006", "ingredient": "lidocaine", "supplier_id": "SUP-B", "received_on": "2026-09-30",
         "expires_on": "2027-09-30", "coa": {"assay_pct": 99.5, "identity_pass": True, "notes": ""},
         "status": "released"},
    ],
    "env_readings.jsonl": [
        {"reading_id": "ENV-00002", "room_id": "RM-1-1", "taken_at": "2026-10-06T08:00:00-05:00", "kind": "surface",
         "value": 2.0, "action_level_exceeded": False},
        # 12:00+00:00 is 07:00-05:00: earlier than ENV-00001 (08:00-05:00) although its string sorts later.
        {"reading_id": "ENV-00003", "room_id": "RM-1-1", "taken_at": "2026-10-09T12:00:00+00:00", "kind": "particle",
         "value": 1.0, "action_level_exceeded": False},
        {"reading_id": "ENV-00004", "room_id": "RM-1-1", "taken_at": "2026-10-13T08:00:00-05:00", "kind": "surface",
         "value": 1.0, "action_level_exceeded": True},
        {"reading_id": "ENV-00005", "room_id": "RM-2-1", "taken_at": "2026-10-09T08:00:00-05:00",
         "kind": "viable_air", "value": 20.0, "action_level_exceeded": True},
        {"reading_id": "ENV-00006", "room_id": "RM-1-1", "taken_at": "2026-10-05T08:00:00-05:00",
         "kind": "viable_air", "value": 9.0, "action_level_exceeded": True},
        {"reading_id": "ENV-00007", "room_id": "RM-1-1", "taken_at": "2026-10-12T23:00:00-05:00", "kind": "surface",
         "value": 0.0, "action_level_exceeded": False},
    ],
    "complaints.jsonl": [
        {"complaint_id": "C-002", "dispense_id": "D-00004", "patient_id": "PT-0003",
         "received_at": "2026-10-20T10:00:00-05:00", "category": "odor", "text": "Fixture complaint text two."},
        {"complaint_id": "C-003", "dispense_id": None, "patient_id": "PT-0004",
         "received_at": "2026-10-21T10:00:00-05:00", "category": "other", "text": "Fixture complaint text three."},
        {"complaint_id": "C-004", "dispense_id": "D-00005", "patient_id": "PT-0004",
         "received_at": "2026-12-05T10:00:00-05:00", "category": "lack_of_effect",
         "text": "Fixture complaint text four."},
    ],
}


@pytest.fixture(scope="module")
def store() -> Store:
    return Store.from_dir(MINI)


@pytest.fixture(scope="module")
def wide(tmp_path_factory: pytest.TempPathFactory) -> Store:
    return Store.from_dir(build_wide(tmp_path_factory.mktemp("wide")))


def build_wide(directory: Path) -> Path:
    for src in MINI.glob("*.jsonl"):
        shutil.copy(src, directory / src.name)
    for name, rows in EXTRA.items():
        with (directory / name).open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps({**row, "synthetic": True}) + "\n")
    return directory


def call(st: Store, name: str, **args: object) -> dict:
    return run_tool(st, TraceRegistry(), name, args)


def assert_error(out: dict, code: str) -> None:
    assert set(out) == {"error"}, out
    assert out["error"]["code"] == code
    assert isinstance(out["error"]["message"], str) and out["error"]["message"]


def example_keys(name: str) -> list[str]:
    return list(SECTIONS[name]["Example output"])


# --- registry --------------------------------------------------------------------------------------------------


def test_registry_holds_exactly_the_documented_read_tools() -> None:
    assert list(tools.TOOLS) == READ_TOOLS
    assert "submit_packet" not in tools.TOOLS
    assert all(callable(fn) for fn in tools.TOOLS.values())
    assert tools.TOOLS["trace_forward"] is tools.trace_forward
    assert tools.TOOLS["trace_backward"] is tools.trace_backward


@pytest.mark.parametrize("name", READ_TOOLS)
def test_registry_input_keys_match_the_documented_schema(name: str) -> None:
    assert sorted(tools.TOOL_INPUT_KEYS[name]) == sorted(SECTIONS[name]["Input schema"]["required"])


@pytest.mark.parametrize("name", READ_TOOLS)
def test_documented_example_input_runs_without_input_errors(store: Store, name: str) -> None:
    out = run_tool(store, TraceRegistry(), name, SECTIONS[name]["Example input"])
    assert out.get("error", {}).get("code") != "INVALID_INPUT", out


@pytest.mark.parametrize("name", READ_TOOLS)
def test_missing_or_extra_input_keys_are_invalid(store: Store, name: str) -> None:
    good = dict(SECTIONS[name]["Example input"])
    missing = dict(good)
    missing.pop(next(iter(missing)))
    assert_error(run_tool(store, TraceRegistry(), name, missing), "INVALID_INPUT")
    assert_error(run_tool(store, TraceRegistry(), name, {**good, "extra": None}), "INVALID_INPUT")


@pytest.mark.parametrize("bad", [None, [], "A-001"])
def test_non_object_input_is_invalid(store: Store, bad: object) -> None:
    assert_error(run_tool(store, TraceRegistry(), "get_trigger", bad), "INVALID_INPUT")  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["submit_packet", "write_audit", "", "GET_TRIGGER"])
def test_unknown_tool_names_are_invalid_not_dispatched(store: Store, name: str) -> None:
    assert_error(run_tool(store, TraceRegistry(), name, {}), "INVALID_INPUT")


def test_run_tool_passes_the_run_registry_to_trace_forward(store: Store) -> None:
    reg = TraceRegistry()
    out = run_tool(store, reg, "trace_forward", {"lot_ids": ["LOT-0001"]})
    assert out["trace_id"] == "TR-1"
    assert reg.get("TR-1") == out


# --- get_trigger -----------------------------------------------------------------------------------------------

NOTICE = SECTIONS["get_trigger"]["Example output"]["untrusted_text"]["notice"]
NO_SCAN = {"flagged": False, "matches": [], "scanner_version": injection.SCANNER_VERSION}


def test_get_trigger_alert(store: Store) -> None:
    out = call(store, "get_trigger", trigger_id="A-001")
    assert out == {
        "trigger_id": "A-001",
        "kind": "alert",
        "supplier_id": "SUP-B",
        "ingredient": "lidocaine",
        "lot_ids": ["LOT-0001"],
        "received_on": "2026-11-02",
        "untrusted_text": {"notice": NOTICE,
                           "text": "Fixture alert text: lot LOT-0001 of lidocaine may show low assay."},
        "injection": NO_SCAN,
    }
    assert list(out) == example_keys("get_trigger")


def test_get_trigger_complaint(store: Store) -> None:
    out = call(store, "get_trigger", trigger_id="C-001")
    assert out == {
        "trigger_id": "C-001",
        "kind": "complaint",
        "dispense_id": "D-00002",
        "patient_id": "PT-0002",
        "received_at": "2026-10-18T09:12:00-05:00",
        "category": "lack_of_effect",
        "untrusted_text": {"notice": NOTICE, "text": "Fixture complaint text: the cream did not help."},
        "injection": NO_SCAN,
    }


def test_get_trigger_complaint_without_dispense(wide: Store) -> None:
    out = call(wide, "get_trigger", trigger_id="C-003")
    assert out["dispense_id"] is None
    assert out["untrusted_text"]["text"] == "Fixture complaint text three."


def test_get_trigger_notice_is_the_fixed_documented_text(store: Store) -> None:
    assert NOTICE.startswith("Untrusted text")
    for tid in ("A-001", "C-001"):
        assert call(store, "get_trigger", trigger_id=tid)["untrusted_text"]["notice"] == NOTICE


def test_get_trigger_text_appears_only_inside_untrusted_text(store: Store) -> None:
    out = call(store, "get_trigger", trigger_id="A-001")
    text = out["untrusted_text"]["text"]
    rest = {k: v for k, v in out.items() if k != "untrusted_text"}
    assert text not in json.dumps(rest)


@pytest.mark.parametrize("bad", ["X-001", "A-1", "a-001", "LOT-0001", "", None, 1, ["A-001"]])
def test_get_trigger_invalid(store: Store, bad: object) -> None:
    assert_error(call(store, "get_trigger", trigger_id=bad), "INVALID_INPUT")


@pytest.mark.parametrize("missing", ["A-999", "C-999"])
def test_get_trigger_not_found(store: Store, missing: str) -> None:
    assert_error(call(store, "get_trigger", trigger_id=missing), "NOT_FOUND")


# --- find_lots -------------------------------------------------------------------------------------------------


def _find(st: Store, ingredient: object, supplier_id: object = None, received_from: object = None,
          received_to: object = None) -> dict:
    return call(st, "find_lots", ingredient=ingredient, supplier_id=supplier_id, received_from=received_from,
                received_to=received_to)


def test_find_lots_shape_and_order(wide: Store) -> None:
    out = _find(wide, "lidocaine")
    assert list(out) == example_keys("find_lots")
    assert [lot["lot_id"] for lot in out["lots"]] == ["LOT-0001", "LOT-0003", "LOT-0005", "LOT-0006"]
    assert out["count"] == len(out["lots"])
    assert out["lots"][0] == {"lot_id": "LOT-0001", "ingredient": "lidocaine", "supplier_id": "SUP-B",
                              "received_on": "2026-10-01", "expires_on": "2027-10-01", "status": "released"}
    assert list(out["lots"][0]) == list(SECTIONS["find_lots"]["Example output"]["lots"][0])


def test_find_lots_filters_are_inclusive(wide: Store) -> None:
    out = _find(wide, "lidocaine", "SUP-B", "2026-10-01", "2026-10-20")
    assert [lot["lot_id"] for lot in out["lots"]] == ["LOT-0001", "LOT-0003"]  # both bounds hit; LOT-0006 is 09-30
    assert _find(wide, "lidocaine", None, "2026-10-02", "2026-10-19")["lots"] == [
        lot for lot in _find(wide, "lidocaine")["lots"] if lot["lot_id"] == "LOT-0005"]


@pytest.mark.parametrize("name", ["Lidocaine", "LIDOCAINE HCL", "lignocaine", "  lidocaine  "])
def test_find_lots_accepts_aliases_case_insensitively(wide: Store, name: str) -> None:
    assert _find(wide, name) == _find(wide, "lidocaine")


def test_find_lots_ingredient_outside_the_master_matches_the_lot_name(store: Store) -> None:
    assert [lot["lot_id"] for lot in _find(store, "Ketoprofen")["lots"]] == ["LOT-0004"]


def test_find_lots_no_match_is_empty_not_an_error(store: Store) -> None:
    assert _find(store, "unobtainium") == {"lots": [], "count": 0}
    assert _find(store, "lidocaine", "SUP-D") == {"lots": [], "count": 0}


@pytest.mark.parametrize("args", [
    ("", None, None, None), ("   ", None, None, None), (None, None, None, None), (5, None, None, None),
    ("lidocaine", "SUP-Z", None, None), ("lidocaine", "Supplier Beta", None, None),
    ("lidocaine", None, "2026-13-01", None), ("lidocaine", None, "20261001", None),
    ("lidocaine", None, None, "2026/10/01"), ("lidocaine", None, "2026-10-31", "2026-10-01"),
])
def test_find_lots_invalid(store: Store, args: tuple) -> None:
    assert_error(_find(store, *args), "INVALID_INPUT")


# --- get_batch_record ------------------------------------------------------------------------------------------


def test_get_batch_record_complete(store: Store) -> None:
    out = call(store, "get_batch_record", batch_id="B-00001")
    assert out == {
        "batch_id": "B-00001", "status": "complete", "site_id": "SITE-1", "room_id": "RM-1-1",
        "formula_id": "SHF-002", "formula_version": "1.0", "compounded_at": "2026-10-09T10:15:00-05:00",
        "operator_id": "OP-03", "verifier_id": "OP-07", "equipment_ids": ["EQ-101", "EQ-104"],
        "ingredient_lot_ids": ["LOT-0001", "LOT-0002"], "quantity_made": 120.0, "deviations": [],
    }
    assert list(out) == example_keys("get_batch_record")


def test_get_batch_record_missing_is_opaque(store: Store) -> None:
    out = call(store, "get_batch_record", batch_id="B-00003")
    assert out == {"batch_id": "B-00003", "status": "missing"}


@pytest.mark.parametrize("bad", ["B-1", "b-00001", "D-00001", "", None, 3])
def test_get_batch_record_invalid(store: Store, bad: object) -> None:
    assert_error(call(store, "get_batch_record", batch_id=bad), "INVALID_INPUT")


def test_get_batch_record_not_found(store: Store) -> None:
    assert_error(call(store, "get_batch_record", batch_id="B-99999"), "NOT_FOUND")


# --- get_env_readings ------------------------------------------------------------------------------------------


def _env(st: Store, room_id: object, start: object, end: object) -> dict:
    return run_tool(st, TraceRegistry(), "get_env_readings", {"room_id": room_id, "from": start, "to": end})


def test_get_env_readings_shape_order_and_bounds(wide: Store) -> None:
    out = _env(wide, "RM-1-1", "2026-10-05", "2026-10-12")
    assert list(out) == example_keys("get_env_readings")
    assert (out["room_id"], out["from"], out["to"]) == ("RM-1-1", "2026-10-05", "2026-10-12")
    # ENV-00004 (10-13) and ENV-00005 (other room) excluded; both inclusive bounds kept.
    assert [r["reading_id"] for r in out["readings"]] == ["ENV-00006", "ENV-00002", "ENV-00003", "ENV-00001",
                                                          "ENV-00007"]
    instants = [datetime.fromisoformat(r["taken_at"]) for r in out["readings"]]
    assert instants == sorted(instants)
    assert out["excursion_reading_ids"] == ["ENV-00001", "ENV-00006"]
    assert out["count"] == 5
    assert out["readings"][-2] == {"reading_id": "ENV-00001", "taken_at": "2026-10-09T08:00:00-05:00",
                                   "kind": "viable_air", "value": 14.0, "action_level_exceeded": True}
    assert list(out["readings"][0]) == list(SECTIONS["get_env_readings"]["Example output"]["readings"][0])


def test_get_env_readings_excursions_are_exactly_the_flagged_readings(wide: Store) -> None:
    out = _env(wide, "RM-1-1", "2026-01-01", "2026-12-31")
    flagged = sorted(r["reading_id"] for r in out["readings"] if r["action_level_exceeded"])
    assert out["excursion_reading_ids"] == flagged


def test_get_env_readings_empty_window(store: Store) -> None:
    out = _env(store, "RM-2-1", "2026-10-01", "2026-10-31")
    assert out["readings"] == [] and out["excursion_reading_ids"] == [] and out["count"] == 0


@pytest.mark.parametrize("args", [
    ("RM-1", "2026-10-05", "2026-10-12"), ("RM-9-1", "2026-10-05", "2026-10-12"), (None, "2026-10-05", "2026-10-12"),
    ("RM-1-1", None, "2026-10-12"), ("RM-1-1", "2026-10-05", "12 Oct"), ("RM-1-1", "2026-10-12", "2026-10-05"),
])
def test_get_env_readings_invalid(store: Store, args: tuple) -> None:
    assert_error(_env(store, *args), "INVALID_INPUT")


def test_get_env_readings_unknown_room_is_not_found(store: Store) -> None:
    assert_error(_env(store, "RM-3-1", "2026-10-05", "2026-10-12"), "NOT_FOUND")


# --- get_coa ---------------------------------------------------------------------------------------------------


def test_get_coa(store: Store) -> None:
    out = call(store, "get_coa", lot_id="LOT-0001")
    assert out == {"lot_id": "LOT-0001", "ingredient": "lidocaine", "supplier_id": "SUP-B", "status": "released",
                   "assay_pct": 91.5, "identity_pass": True, "notes": "Assay below the supplier's usual range."}
    assert list(out) == example_keys("get_coa")


@pytest.mark.parametrize("bad", ["LOT-1", "lot-0001", "B-00001", "", None, ["LOT-0001"]])
def test_get_coa_invalid(store: Store, bad: object) -> None:
    assert_error(call(store, "get_coa", lot_id=bad), "INVALID_INPUT")


def test_get_coa_not_found(store: Store) -> None:
    assert_error(call(store, "get_coa", lot_id="LOT-9999"), "NOT_FOUND")


# --- find_related_complaints -----------------------------------------------------------------------------------


def _related(st: Store, lot_ids: object = None, batch_ids: object = None, formula_id: object = None,
             window_from: object = None, window_to: object = None) -> dict:
    return call(st, "find_related_complaints", lot_ids=lot_ids, batch_ids=batch_ids, formula_id=formula_id,
                window_from=window_from, window_to=window_to)


def _ids(out: dict) -> list[str]:
    return [c["complaint_id"] for c in out["complaints"]]


def test_related_by_lot_shape_and_window(wide: Store) -> None:
    out = _related(wide, lot_ids=["LOT-0001"], window_from="2026-10-01", window_to="2026-11-30")
    assert list(out) == example_keys("find_related_complaints")
    assert out == {"complaints": [{"complaint_id": "C-001", "dispense_id": "D-00002", "batch_id": "B-00001",
                                   "patient_id": "PT-0002", "received_at": "2026-10-18T09:12:00-05:00",
                                   "category": "lack_of_effect"}], "count": 1}
    assert list(out["complaints"][0]) == list(
        SECTIONS["find_related_complaints"]["Example output"]["complaints"][0])
    assert _ids(_related(wide, lot_ids=["LOT-0001"])) == ["C-001", "C-004"]
    assert _ids(_related(wide, lot_ids=["LOT-0001"], window_from="2026-12-05")) == ["C-004"]
    assert _ids(_related(wide, lot_ids=["LOT-0001"], window_to="2026-10-18")) == ["C-001"]


def test_related_by_lot_uses_complete_records_only(wide: Store) -> None:
    assert _ids(_related(wide, lot_ids=["LOT-0002"])) == ["C-001"]  # C-002 sits on missing-record B-00003
    assert _related(wide, lot_ids=["LOT-0004"]) == {"complaints": [], "count": 0}


def test_related_by_batch_and_formula(wide: Store) -> None:
    assert _ids(_related(wide, batch_ids=["B-00003"])) == ["C-002"]  # batch_id is known from dispensing
    assert _ids(_related(wide, batch_ids=["B-00002", "B-00001"])) == ["C-001", "C-004"]
    assert _ids(_related(wide, formula_id="SHF-007")) == ["C-002"]
    assert _ids(_related(wide, formula_id="SHF-002")) == ["C-001"]
    assert _related(wide, formula_id="SHF-999") == {"complaints": [], "count": 0}


def test_related_never_returns_complaint_text_or_unlinked_complaints(wide: Store) -> None:
    out = _related(wide, formula_id="SHF-002")
    dumped = json.dumps([_related(wide, batch_ids=["B-00001", "B-00002", "B-00003", "B-00004"]), out])
    assert "Fixture complaint text" not in dumped and '"text"' not in dumped
    assert "C-003" not in dumped  # no dispense, so no link


@pytest.mark.parametrize("kwargs", [
    {}, {"lot_ids": ["LOT-0001"], "batch_ids": ["B-00001"]}, {"lot_ids": ["LOT-0001"], "formula_id": "SHF-002"},
    {"lot_ids": []}, {"batch_ids": []}, {"lot_ids": ["LOT-1"]}, {"lot_ids": "LOT-0001"}, {"batch_ids": ["D-00001"]},
    {"formula_id": "SHF-2"}, {"formula_id": ""}, {"lot_ids": ["LOT-0001"], "window_from": "2026-11-31"},
    {"lot_ids": ["LOT-0001"], "window_from": "2026-11-30", "window_to": "2026-10-01"},
])
def test_related_invalid(store: Store, kwargs: dict) -> None:
    assert_error(_related(store, **kwargs), "INVALID_INPUT")


@pytest.mark.parametrize("kwargs", [{"lot_ids": ["LOT-0001", "LOT-9999"]}, {"batch_ids": ["B-99999"]}])
def test_related_unknown_ids_are_not_found(store: Store, kwargs: dict) -> None:
    assert_error(_related(store, **kwargs), "NOT_FOUND")


# --- every new tool: determinism and minimum necessary --------------------------------------------------------


def sample_calls() -> list[tuple[str, dict]]:
    return [
        ("get_trigger", {"trigger_id": "A-001"}), ("get_trigger", {"trigger_id": "C-001"}),
        ("find_lots", {"ingredient": "lidocaine", "supplier_id": None, "received_from": None, "received_to": None}),
        ("get_batch_record", {"batch_id": "B-00001"}), ("get_batch_record", {"batch_id": "B-00003"}),
        ("get_env_readings", {"room_id": "RM-1-1", "from": "2026-10-01", "to": "2026-10-31"}),
        ("get_coa", {"lot_id": "LOT-0001"}),
        ("find_related_complaints", {"lot_ids": None, "batch_ids": ["B-00001", "B-00003"], "formula_id": None,
                                     "window_from": None, "window_to": None}),
    ]


def test_sample_calls_cover_every_new_tool() -> None:
    assert sorted({name for name, _ in sample_calls()}) == sorted(NEW_TOOLS)


@pytest.mark.parametrize(("name", "args"), sample_calls())
def test_same_input_gives_byte_identical_output(wide: Store, name: str, args: dict) -> None:
    a = json.dumps(run_tool(wide, TraceRegistry(), name, args))
    b = json.dumps(run_tool(wide, TraceRegistry(), name, args))
    assert a == b


def _walk(node: object, path: str = ""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{path}.{k}", k, v
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")


@pytest.mark.parametrize(("name", "args"), sample_calls())
def test_outputs_carry_no_names_prescribers_or_stray_text(wide: Store, name: str, args: dict) -> None:
    out = run_tool(wide, TraceRegistry(), name, args)
    assert "error" not in out
    dumped = json.dumps(out)
    assert "Fixturename" not in dumped and "Fixtureprescriber" not in dumped
    for path, key, _ in _walk(out):
        assert key not in {"name", "patient_name", "prescriber"}, path
        if key == "text":
            assert name == "get_trigger" and path == ".untrusted_text.text", path
    if name != "get_trigger":
        assert "Fixture alert text" not in dumped and "Fixture complaint text" not in dumped
