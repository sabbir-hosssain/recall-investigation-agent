"""S4.4: docs/HARNESS.md. Every table cell has a source or names who supplies it.

The tests check rules, not today's values: a cell may hold a figure (its row then needs a source) or name a
supplier ("orchestrator fills at merge", "architect supplies at Gate 3"). When the orchestrator fills the M4 row
and the architect's Gate 3 figures arrive, these tests keep passing as long as each figure has a source.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs" / "HARNESS.md").read_text(encoding="utf-8")
DEMO1_COMMIT = "409c0e3"
DEMO1_FILE = "compound-intake-demo/blob/409c0e3/docs/HARNESS.md"
SUPPLIER = re.compile(r"\b(architect|orchestrator)\b[^|]*\b(supplies|fills)\b", re.IGNORECASE)
GATE_SOURCED = re.compile(r"architect|gate|STATED", re.IGNORECASE)
PROTECTED = [line.strip() for line in (ROOT / ".claude/protected-paths.txt").read_text().splitlines()
             if line.strip() and not line.startswith("#")]


# ---------- helpers ----------

def section(title_start: str) -> str:
    parts = re.split(r"^## (.+)$", DOC, flags=re.MULTILINE)
    hits = [parts[i + 1] for i in range(1, len(parts), 2) if parts[i].strip().startswith(title_start)]
    assert len(hits) == 1, f"HARNESS.md needs exactly one '## {title_start}…' section"
    return hits[0]


def table(text: str) -> tuple[list[str], list[list[str]]]:
    """The first pipe table in `text`: (header, rows)."""
    lines = [ln for ln in text.splitlines() if ln.startswith("|")]
    assert len(lines) >= 3, "expected a markdown table"
    cells = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
    header, rows = cells[0], cells[2:]
    for row in rows:
        assert len(row) == len(header), f"row {row[0]!r} has {len(row)} cells, header has {len(header)}"
    return header, rows


def preamble() -> str:
    return DOC.split("\n## ", 1)[0]


SOURCES = section("Sources")
COMPARISON = section("Compared with compound-intake-demo")
CHANGE = section("What I'd change")
MAIN_HEADER, MAIN_ROWS = table(preamble())
CMP_HEADER, CMP_ROWS = table(COMPARISON)


def row_has_source(label: str) -> bool:
    return re.search(rf"^- (\*\*)?{re.escape(label)} row\b", SOURCES, flags=re.MULTILINE) is not None


def first_int(text: str) -> int | None:
    m = re.search(r"\d+", text)
    return int(m.group()) if m else None


def minutes(text: str) -> int | None:
    m = re.search(r"(\d+) h (\d+) min", text)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"(\d+) min", text)
    return int(m.group(1)) if m else None


def sides(cell: str) -> tuple[str, str]:
    demo1, sep, here = cell.partition(" · ")
    assert sep, f"comparison cell {cell!r} must read 'demo 1 · this repo'"
    return demo1, here


def cmp_row(label: str) -> dict[str, str]:
    hits = [r for r in CMP_ROWS if r[0] == label]
    assert len(hits) == 1, f"comparison table needs exactly one {label!r} row"
    return dict(zip(CMP_HEADER, hits[0], strict=True))


# ---------- main table ----------

def test_main_table_has_every_milestone_row() -> None:
    labels = [r[0] for r in MAIN_ROWS]
    for label in ("M0 + Gate 1", "M1", "M2", "M3", "M4"):
        assert label in labels


@pytest.mark.parametrize("row", MAIN_ROWS, ids=lambda r: r[0])
def test_every_main_cell_has_a_source_or_names_its_supplier(row: list[str]) -> None:
    label, cells = row[0], row[1:]
    sourced = row_has_source(label)
    for column, cell in zip(MAIN_HEADER[1:], cells, strict=True):
        assert cell, f"{label} / {column} is empty"
        assert sourced or SUPPLIER.search(cell), (
            f"{label} / {column} = {cell!r}: add a '- {label} row:' bullet to Sources or name who supplies it")


@pytest.mark.parametrize("row", MAIN_ROWS, ids=lambda r: r[0])
def test_architect_minutes_and_spend_come_from_the_gates(row: list[str]) -> None:
    for column in ("Architect min", "Spend"):
        cell = row[MAIN_HEADER.index(column)]
        assert GATE_SOURCED.search(cell), f"{row[0]} / {column} = {cell!r} must name a gate, STATED or the architect"


def test_supplier_check_catches_an_unsourced_figure() -> None:
    assert not row_has_source("M9")
    assert not SUPPLIER.search("42")
    assert SUPPLIER.search("architect supplies at Gate 3")
    assert SUPPLIER.search("orchestrator fills at merge")


# ---------- comparison with demo 1 ----------

def test_comparison_links_demo1_report_at_its_commit() -> None:
    assert DEMO1_FILE in COMPARISON
    assert DEMO1_COMMIT in SOURCES


@pytest.mark.parametrize("row", CMP_ROWS, ids=lambda r: r[0])
def test_every_comparison_cell_has_a_source_or_names_its_supplier(row: list[str]) -> None:
    by_col = dict(zip(CMP_HEADER, row, strict=True))
    source = by_col["Source"]
    assert source, f"comparison row {row[0]!r} has no source"
    totals_row = source.startswith("sums of")
    if not totals_row:
        assert DEMO1_COMMIT in source, f"comparison row {row[0]!r} must cite demo 1's file at {DEMO1_COMMIT}"
        assert "this repo" in source
    for column in CMP_HEADER[1:-1]:
        demo1, here = sides(by_col[column])
        assert demo1 and here, f"{row[0]} / {column} has an empty side"


def test_comparison_covers_every_milestone_and_both_totals() -> None:
    for label in ("M0 + Gate 1", "M1", "M2", "M3", "M4", "M1–M3 total", "M1–M4 total"):
        cmp_row(label)


def test_this_repo_cells_match_the_main_table() -> None:
    issues = MAIN_HEADER.index("Issues closed")
    live = MAIN_HEADER.index("Live calls")
    for label, row in ((r[0], r) for r in MAIN_ROWS):
        if label == "M0 + Gate 1" or SUPPLIER.search(row[issues]):
            continue
        cmp = cmp_row(label)
        assert first_int(sides(cmp["Issues closed"])[1]) == first_int(row[issues])
        assert first_int(sides(cmp["Live calls"])[1]) == first_int(row[live])


SUMMED = {"Issues closed": first_int, "Blocking reviewer catches": first_int, "Escalations": first_int,
          "Hard-gate fails on main": first_int, "Wall-clock": minutes, "Live calls": first_int}


@pytest.mark.parametrize("column", SUMMED)
@pytest.mark.parametrize("side", [0, 1], ids=["demo1", "this_repo"])
def test_totals_add_up(column: str, side: int) -> None:
    parse = SUMMED[column]

    def value(label: str) -> int | None:
        return parse(sides(cmp_row(label)[column])[side])

    m1_m3 = [value(m) for m in ("M1", "M2", "M3")]
    assert None not in m1_m3
    assert value("M1–M3 total") == sum(m1_m3)  # type: ignore[arg-type]
    m4, whole = value("M4"), value("M1–M4 total")
    if whole is not None:  # this repo's side is filled at merge; until then it names the orchestrator
        assert m4 is not None
        assert whole == sum(m1_m3) + m4  # type: ignore[arg-type]


def test_comparison_says_where_the_tables_differ() -> None:
    lowered = COMPARISON.lower()
    for topic in ("orchestrator catches", "lane", "spend", "architect minutes"):
        assert topic in lowered, f"comparison should say how '{topic}' is measured differently"


# ---------- what I'd change ----------

def consolidated_items() -> list[str]:
    _, _, tail = CHANGE.partition("### Consolidated")
    assert tail, "What I'd change needs a '### Consolidated' list"
    return re.findall(r"^\d+\. (.+)$", tail, flags=re.MULTILINE)


def test_milestone_observations_are_kept() -> None:
    for milestone in ("M1", "M2", "M3"):
        assert re.search(rf"^- {milestone} harness (defects observed|observations):", CHANGE, flags=re.MULTILINE)


def test_consolidated_list_is_short_and_non_empty() -> None:
    assert 1 <= len(consolidated_items()) <= 12


def _is_protected(path: str) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in PROTECTED)


@pytest.mark.parametrize("item", consolidated_items(), ids=lambda s: s[:40])
def test_items_touching_protected_paths_say_so(item: str) -> None:
    paths = re.findall(r"`([^`]+)`", item)
    if any(_is_protected(p) for p in paths):
        assert "(Protected:" in item, f"item names a protected path but isn't marked: {item[:80]}"


def test_consolidated_list_marks_protected_items_as_architect_proposals() -> None:
    _, _, tail = CHANGE.partition("### Consolidated")
    intro = tail.split("\n1. ", 1)[0]
    assert "(Protected: …)" in intro and "architect" in intro


def test_protected_check_catches_an_unmarked_item() -> None:
    assert _is_protected("CLAUDE.md") and _is_protected(".claude/agents/builder.md")
    assert not _is_protected("docs/PLAN.md")
