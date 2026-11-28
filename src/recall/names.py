"""Patient names, for display only (CLAUDE.md invariant 4; ADR-0004).

Tools return patient IDs, never names. This is the only module that reads `Patient.name`; it joins names onto IDs
at the edge (the viewer export, the CLI). The agent and its adapters must never import it (tests/test_architecture.py).
All names are synthetic.
"""

from __future__ import annotations

from collections.abc import Iterable

from recall.schema import Patient
from recall.store import Store

UNKNOWN = "(unknown patient)"


def patient_names(store: Store, patient_ids: Iterable[str]) -> dict[str, str]:
    """`{patient_id: name}` for each ID, in sorted ID order. An ID not in the store maps to UNKNOWN."""
    names: dict[str, str] = {}
    for pid in sorted(set(patient_ids)):
        record = store.get("patients", pid)
        names[pid] = record.name if isinstance(record, Patient) else UNKNOWN
    return names
