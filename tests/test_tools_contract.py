"""Checks docs/TOOLS.md (frozen tool contracts) is well formed and agrees with SPEC §5 and schema.py."""

import json
import re
from pathlib import Path

import pytest

from recall import schema as s

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs/TOOLS.md").read_text()
SPEC_TOOLS = ["get_trigger", "find_lots", "trace_forward", "trace_backward", "get_batch_record",
              "get_env_readings", "get_coa", "find_related_complaints"]
ID_LIKE = re.compile(r"^(SITE|RM|SUP|LOT|B|SHF|OP|EQ|ENV|PT|D|RX|C|A|TR)-[0-9A-Z-]+$")
ID_TYPES = {"SITE": s.SiteId, "RM": s.RoomId, "SUP": s.SupplierId, "LOT": s.LotId, "B": s.BatchId,
            "SHF": s.FormulaId, "OP": s.OperatorId, "EQ": s.EquipmentId, "ENV": s.ReadingId, "PT": s.PatientId,
            "D": s.DispenseId, "RX": s.RxId, "C": s.ComplaintId, "A": s.AlertId, "TR": s.TraceId}


def _sections() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for chunk in re.split(r"^### `", DOC, flags=re.MULTILINE)[1:]:
        name = chunk.split("`", 1)[0]
        blocks = dict(re.findall(r"^(Input schema|Example input|Example output)\n```json\n(.*?)\n```", chunk,
                                 flags=re.MULTILINE | re.DOTALL))
        out[name] = {k: json.loads(v) for k, v in blocks.items()}
    return out


SECTIONS = _sections()


def test_documents_exactly_the_spec_tools_plus_submit_packet() -> None:
    assert list(SECTIONS) == [*SPEC_TOOLS, "submit_packet"]
    assert 'TOOLS_VERSION = "1.0"' in DOC


@pytest.mark.parametrize("name", list(SECTIONS))
def test_each_tool_has_schema_and_examples(name: str) -> None:
    assert set(SECTIONS[name]) == {"Input schema", "Example input", "Example output"}


def _assert_strict(node: dict, where: str) -> None:
    for banned in ("pattern", "format", "minItems", "maxItems", "minLength", "maxLength"):
        assert banned not in node, f"{where}: '{banned}' kept out of model-facing schemas (TOOLS.md convention 2)"
    if "anyOf" in node:
        for i, option in enumerate(node["anyOf"]):
            _assert_strict(option, f"{where}.anyOf[{i}]")
        return
    if node.get("type") == "object":
        assert node.get("additionalProperties") is False, f"{where}: additionalProperties must be false"
        assert sorted(node["required"]) == sorted(node["properties"]), f"{where}: every property is required"
        for key, child in node["properties"].items():
            _assert_strict(child, f"{where}.{key}")
    if node.get("type") == "array":
        _assert_strict(node["items"], f"{where}[]")


@pytest.mark.parametrize("name", list(SECTIONS))
def test_input_schemas_follow_the_strict_pattern(name: str) -> None:
    _assert_strict(SECTIONS[name]["Input schema"], name)


def _conforms(value: object, node: dict) -> bool:
    if "anyOf" in node:
        return any(_conforms(value, option) for option in node["anyOf"])
    if "enum" in node and value not in node["enum"]:
        return False
    match node.get("type"):
        case "null":
            return value is None
        case "string":
            return isinstance(value, str)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "array":
            return isinstance(value, list) and all(_conforms(v, node["items"]) for v in value)
        case "object":
            return (isinstance(value, dict) and set(value) == set(node["properties"])
                    and all(_conforms(value[k], node["properties"][k]) for k in value))
    return False


@pytest.mark.parametrize("name", list(SECTIONS))
def test_example_input_conforms_to_its_schema(name: str) -> None:
    assert _conforms(SECTIONS[name]["Example input"], SECTIONS[name]["Input schema"])


def _walk(node: object, path: str = ""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{path}.{k}", k, v
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, f"{path}[{i}]")


@pytest.mark.parametrize("name", SPEC_TOOLS)
def test_example_outputs_carry_no_names_and_text_only_in_get_trigger(name: str) -> None:
    for path, key, _ in _walk(SECTIONS[name]["Example output"]):
        assert key not in {"name", "patient_name", "prescriber"}, f"{name}{path}: tools return IDs, never names"
        if key == "text":
            assert name == "get_trigger" and path == ".untrusted_text.text", f"{name}{path}: untrusted text leak"


@pytest.mark.parametrize("name", list(SECTIONS))
def test_ids_in_examples_use_schema_formats(name: str) -> None:
    from pydantic import TypeAdapter

    for _, _, value in _walk([SECTIONS[name]["Example input"], SECTIONS[name]["Example output"]]):
        values = value if isinstance(value, list) else [value]
        for v in values:
            if isinstance(v, str) and ID_LIKE.match(v):
                TypeAdapter(ID_TYPES[v.split("-", 1)[0]]).validate_python(v)


def test_trace_forward_example_counts_agree_with_its_lists() -> None:
    out = SECTIONS["trace_forward"]["Example output"]
    assert out["patient_ids"] == sorted({d["patient_id"] for d in out["dispenses"]})
    c = out["counts"]
    assert (c["lots"], c["batches"], c["dispenses"], c["patients"]) == (
        len(out["lot_ids"]), len(out["batches"]), len(out["dispenses"]), len(out["patient_ids"]))
    assert sum(c["dispenses_by_site"].values()) == sum(c["dispenses_by_channel"].values()) == c["dispenses"]


def test_submit_packet_schema_mirrors_the_pydantic_model() -> None:
    sec = SECTIONS["submit_packet"]
    packet = s.SubmitPacket.model_validate(sec["Example input"])
    assert set(sec["Input schema"]["properties"]) == set(s.SubmitPacket.model_fields)
    action_enum = sec["Input schema"]["properties"]["recommended_action"]["properties"]["action"]["enum"]
    assert action_enum == [a.value for a in s.RecommendedActionCode]
    hypothesis = sec["Input schema"]["properties"]["hypotheses"]["items"]["properties"]
    assert set(hypothesis) == set(s.Hypothesis.model_fields)
    assert hypothesis["root_cause"]["enum"] == [c.value for c in s.RootCause]
    question = sec["Input schema"]["properties"]["open_questions"]["items"]["properties"]
    assert set(question) == set(s.OpenQuestion.model_fields)
    assert packet.scope_trace_ids == [SECTIONS["trace_forward"]["Example output"]["trace_id"]]
