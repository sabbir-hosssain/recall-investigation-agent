"""Read-only deterministic tools (docs/TOOLS.md) and the per-run trace registry.

Every tool takes the store (and, for `trace_forward`, the run's `TraceRegistry`) plus the model's input, and
returns a JSON-ready dict. Errors are outputs (Convention 5). No output carries a patient name, a prescriber or
untrusted text (Conventions 6 and 7). A batch with a missing record is opaque (Convention 8).

Implemented here (S1.2): `trace_forward`, `trace_backward`. The other read tools land in S1.3.
"""

from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from pydantic import TypeAdapter, ValidationError

from recall import schema
from recall.store import Store

TOOLS_VERSION = "1.0"

_LOT_ID = TypeAdapter(schema.LotId)
_DISPENSE_ID = TypeAdapter(schema.DispenseId)


class TraceRegistry:
    """Results of one run's `trace_forward` calls, keyed `TR-1`, `TR-2`, … in call order.

    Create one per run; nothing is shared between instances. Stored results are copies, so callers can't alter
    a scope after the fact.
    """

    def __init__(self) -> None:
        self._traces: dict[str, dict[str, Any]] = {}

    def add(self, result: dict[str, Any]) -> str:
        """Store `result` under the next trace ID and return that ID (the result gets a `trace_id` key first)."""
        trace_id = f"TR-{len(self._traces) + 1}"
        self._traces[trace_id] = copy.deepcopy({"trace_id": trace_id, **result})
        return trace_id

    def get(self, trace_id: str) -> dict[str, Any] | None:
        found = self._traces.get(trace_id)
        return None if found is None else copy.deepcopy(found)

    def ids(self) -> list[str]:
        return list(self._traces)

    def __contains__(self, trace_id: object) -> bool:
        return trace_id in self._traces


def _error(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _valid_id(adapter: TypeAdapter, value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        adapter.validate_python(value)
    except ValidationError:
        return False
    return True


def _iso(value: Any) -> str:
    return value.isoformat()


# --- trace_forward ---------------------------------------------------------------------------------------------


def trace_forward(store: Store, registry: TraceRegistry, lot_ids: list[str]) -> dict[str, Any]:
    """Lots → complete batches listing them → dispenses → patients; the result is stored under a new trace ID."""
    if not isinstance(lot_ids, list) or not lot_ids:
        return _error("INVALID_INPUT", "lot_ids must be a non-empty list of lot IDs (LOT-####).")
    bad = [v for v in lot_ids if not _valid_id(_LOT_ID, v)]
    if bad:
        return _error("INVALID_INPUT", f"Not lot IDs (LOT-####): {', '.join(map(str, bad))}.")

    requested = sorted(set(lot_ids))
    known = [lot for lot in requested if store.get("lots", lot) is not None]
    unknown = [lot for lot in requested if lot not in known]

    batches = _complete_batches_using(store, known)
    dispenses = _dispenses_of(store, [b.batch_id for b in batches])
    site_of = {b.batch_id: b.site_id for b in batches}
    known_set = set(known)

    result = {
        "lot_ids": known,
        "unknown_lot_ids": unknown,
        "batches": [
            {
                "batch_id": b.batch_id,
                "site_id": b.site_id,
                "formula_id": b.formula_id,
                "compounded_at": _iso(b.compounded_at),
                "lot_ids": sorted(known_set.intersection(b.ingredient_lot_ids)),
            }
            for b in batches
        ],
        "dispenses": [
            {
                "dispense_id": d.dispense_id,
                "batch_id": d.batch_id,
                "patient_id": d.patient_id,
                "dispensed_at": _iso(d.dispensed_at),
                "channel": d.channel.value,
            }
            for d in dispenses
        ],
    }
    patient_ids = sorted({d.patient_id for d in dispenses})
    result["patient_ids"] = patient_ids
    result["counts"] = {
        "lots": len(known),
        "batches": len(batches),
        "dispenses": len(dispenses),
        "patients": len(patient_ids),
        "dispenses_by_site": _sorted_counts(site_of[d.batch_id] for d in dispenses),
        "dispenses_by_channel": _sorted_counts(d.channel.value for d in dispenses),
    }
    trace_id = registry.add(result)
    return registry.get(trace_id)  # type: ignore[return-value]


def _complete_batches_using(store: Store, lot_ids: list[str]) -> list[schema.Batch]:
    """Convention 8: a batch with a missing record can't be reached from a lot."""
    batches = (store.get("batches", bid) for bid in store.batch_ids_using_lots(lot_ids))
    return [b for b in batches if isinstance(b, schema.Batch) and b.record_status == schema.RecordStatus.COMPLETE]


def _dispenses_of(store: Store, batch_ids: list[str]) -> list[schema.Dispense]:
    if not batch_ids:
        return []
    marks = ",".join("?" * len(batch_ids))
    found = store.select("dispenses", f"batch_id IN ({marks})", batch_ids)
    dispenses = [d for d in found if isinstance(d, schema.Dispense)]
    return sorted(dispenses, key=lambda d: (d.dispensed_at, d.dispense_id))


def _sorted_counts(keys: Any) -> dict[str, int]:
    counts = Counter(keys)
    return {k: counts[k] for k in sorted(counts) if counts[k] > 0}


# --- trace_backward --------------------------------------------------------------------------------------------


def trace_backward(store: Store, dispense_id: str) -> dict[str, Any]:
    """One dispense → its batch → that batch's ingredient lots, operator, room and equipment."""
    if not _valid_id(_DISPENSE_ID, dispense_id):
        return _error("INVALID_INPUT", f"Not a dispense ID (D-#####): {dispense_id!r}.")
    dispense = store.get("dispenses", dispense_id)
    if not isinstance(dispense, schema.Dispense):
        return _error("NOT_FOUND", f"No dispense {dispense_id}.")
    batch = store.get("batches", dispense.batch_id)
    if not isinstance(batch, schema.Batch):
        return _error("NOT_FOUND", f"Dispense {dispense_id} names batch {dispense.batch_id}, which is not in the store.")

    complete = batch.record_status == schema.RecordStatus.COMPLETE
    return {
        "dispense_id": dispense.dispense_id,
        "patient_id": dispense.patient_id,
        "batch_id": batch.batch_id,
        "batch": {
            "site_id": batch.site_id,
            "formula_id": batch.formula_id,
            "compounded_at": _iso(batch.compounded_at),
            "record_status": batch.record_status.value,
            "formula_version": batch.formula_version if complete else None,
            "room_id": batch.room_id if complete else None,
            "operator_id": batch.operator_id if complete else None,
            "verifier_id": batch.verifier_id if complete else None,
            "equipment_ids": sorted(batch.equipment_ids) if complete else None,
        },
        "ingredient_lots": _lot_summaries(store, batch.ingredient_lot_ids) if complete else None,
    }


def _lot_summaries(store: Store, lot_ids: list[str]) -> list[dict[str, Any]]:
    lots = (store.get("lots", lot_id) for lot_id in sorted(lot_ids))
    return [
        {
            "lot_id": lot.lot_id,
            "ingredient": lot.ingredient,
            "supplier_id": lot.supplier_id,
            "received_on": _iso(lot.received_on),
            "status": lot.status.value,
        }
        for lot in lots
        if isinstance(lot, schema.IngredientLot)
    ]
