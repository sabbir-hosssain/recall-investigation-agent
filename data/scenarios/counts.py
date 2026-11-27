"""Print the scenario category x split table.

Run: `uv run python data/scenarios/counts.py` (reads every data/scenarios/*.yaml; no other input).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CATEGORIES = [
    "explicit_alert", "vague_alert", "complaint_to_lot", "red_herring",
    "no_impact", "multi_lot", "missing_data", "adversarial",
]
SPLITS = ["dev", "test"]


def load_specs(directory: Path = HERE) -> list[dict]:
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.yaml"))]


def table(specs: list[dict]) -> str:
    cells = Counter((s["category"], s["split"]) for s in specs)
    width = max(len(c) for c in [*CATEGORIES, "category"])
    lines = [f"{'category':<{width}}  {'dev':>4}  {'test':>4}  {'total':>5}"]
    for cat in CATEGORIES:
        dev, test = cells[(cat, "dev")], cells[(cat, "test")]
        lines.append(f"{cat:<{width}}  {dev:>4}  {test:>4}  {dev + test:>5}")
    dev_total = sum(cells[(c, "dev")] for c in CATEGORIES)
    test_total = sum(cells[(c, "test")] for c in CATEGORIES)
    lines.append(f"{'total':<{width}}  {dev_total:>4}  {test_total:>4}  {dev_total + test_total:>5}")
    return "\n".join(lines)


def main() -> None:
    print(table(load_specs()))


if __name__ == "__main__":
    main()
