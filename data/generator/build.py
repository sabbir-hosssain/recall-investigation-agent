"""Build data/universe/*.jsonl from data/scenarios/*.yaml. Deterministic: seed from config.toml, no clocks, sorted input.

Run: `python -m data.generator.build` (or `make universe`). The specs place the edges (lot -> batch -> dispense ->
patient); this module only fills in the rest (names, operators, readings, ...). Everything is synthetic.
"""

from __future__ import annotations

import json
import random
import tomllib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from recall.schema import (
    UNIVERSE_FILES,
    Batch,
    Channel,
    CoA,
    Complaint,
    Dispense,
    EnvReading,
    IngredientLot,
    Patient,
    ReadingKind,
    RecordStatus,
    Room,
    Site,
    SiteName,
    Supplier,
    SupplierAlert,
    SupplierName,
)

ROOT = Path(__file__).resolve().parents[2]
SITE_ID = "SITE-1"  # the mini universe has one site (SH North); S2.1 adds the others
ROOMS = ["RM-1-1", "RM-1-2"]
FIRST = ["Marlow", "Odessa", "Tavin", "Imara", "Corwin", "Lysandra", "Benedek", "Yselle", "Harlan", "Nerys",
         "Quillon", "Perdita", "Ansel", "Rowena", "Thaddeus", "Elowen", "Garrick", "Sunniva", "Lucan", "Maribel"]
LAST = ["Quenby", "Ashgrove", "Veldt", "Marchetti-Orr", "Pellam", "Dunmore", "Hartigan", "Solberg", "Wrenfield",
        "Tolliver", "Brackett", "Okonjo-Reyes", "Fenwick", "Larkspur", "Mendoza-Vale", "Kettering", "Ostrander",
        "Pruitt", "Lindqvist", "Garnet"]
PRESCRIBERS = ["Dr. Ilse Varrick", "Dr. Omar Delacroix-Pike", "Dr. Hana Brightwater", "Dr. Felix Amarante"]
STATE = "OH"


def _load_specs(scen_dir: Path) -> list[dict[str, Any]]:
    return [yaml.safe_load(p.read_text()) for p in sorted(scen_dir.glob("*.yaml"))]


def _ts(value: str | datetime) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def _patient_no(pid: str) -> int:
    return int(pid.split("-")[1])


def build_records(specs: list[dict[str, Any]], seed: int) -> dict[str, list[Any]]:
    rng = random.Random(seed)
    lots: dict[str, IngredientLot] = {}
    batches: dict[str, Batch] = {}
    dispenses: list[Dispense] = []
    patients: dict[str, Patient] = {}
    complaints: list[Complaint] = []
    alerts: list[SupplierAlert] = []

    for spec in specs:
        for lot in spec["lots"]:
            lots[lot["lot_id"]] = IngredientLot(
                lot_id=lot["lot_id"], ingredient=lot["ingredient"], supplier_id=lot["supplier_id"],
                received_on=lot["received_on"], expires_on=lot["expires_on"],
                coa=CoA(assay_pct=lot["assay_pct"], identity_pass=True, notes=lot.get("notes", "")),
                status=lot["status"],
            )
        for b in spec["batches"]:
            op, ver = rng.sample(range(1, 6), 2)
            batches[b["batch_id"]] = Batch(
                batch_id=b["batch_id"], site_id=SITE_ID, room_id=b["room_id"], formula_id=b["formula_id"],
                formula_version="1.0", compounded_at=_ts(b["compounded_at"]), operator_id=f"OP-{op:02d}",
                verifier_id=f"OP-{ver:02d}", equipment_ids=[f"EQ-{rng.randint(1, 4):03d}"],
                ingredient_lot_ids=b["lots"], quantity_made=float(rng.choice([120, 240, 480])),
                record_status=RecordStatus.COMPLETE,
            )
            for d in b["dispenses"]:
                n = len(dispenses) + 1
                dispense_id = f"D-{n:05d}"
                if "dispense_id" in d and d["dispense_id"] != dispense_id:
                    raise ValueError(f"spec {spec['scenario_id']}: {d['dispense_id']} would be {dispense_id}")
                pid = d["patient_id"]
                if pid not in patients:
                    k = _patient_no(pid)
                    patients[pid] = Patient(
                        patient_id=pid, name=f"{FIRST[k % len(FIRST)]} {LAST[(k * 7) % len(LAST)]}",
                        home_site_id=SITE_ID, channel=rng.choice(list(Channel)), state=STATE,
                    )
                dispenses.append(Dispense(
                    dispense_id=dispense_id, rx_id=f"RX-{n + 40000:05d}", patient_id=pid, batch_id=b["batch_id"],
                    quantity=float(rng.choice([30, 60, 120])), dispensed_at=_ts(d["at"]),
                    prescriber=rng.choice(PRESCRIBERS), channel=patients[pid].channel,
                ))
        t = spec["trigger"]
        if t["kind"] == "alert":
            alerts.append(SupplierAlert(
                alert_id=t["alert_id"], supplier_id=t["supplier_id"], ingredient=t["ingredient"],
                lot_ids=t["lot_ids"], received_on=t["received_on"], text=t["text"]))
        else:
            complaints.append(Complaint(
                complaint_id=t["complaint_id"], dispense_id=t.get("dispense_id"), patient_id=t["patient_id"],
                received_at=_ts(t["received_at"]), category=t["category"], text=t["text"]))

    suppliers = [Supplier(supplier_id=f"SUP-{c}", name=s) for c, s in zip("ABCD", SupplierName, strict=True)]
    readings = _env_readings(rng)
    return {
        "sites.jsonl": [Site(site_id=SITE_ID, name=SiteName.NORTH, state=STATE)],
        "rooms.jsonl": [Room(room_id=r, site_id=SITE_ID) for r in ROOMS],
        "suppliers.jsonl": suppliers,
        "lots.jsonl": sorted(lots.values(), key=lambda x: x.lot_id),
        "batches.jsonl": sorted(batches.values(), key=lambda x: x.batch_id),
        "env_readings.jsonl": readings,
        "patients.jsonl": sorted(patients.values(), key=lambda x: x.patient_id),
        "dispenses.jsonl": dispenses,
        "complaints.jsonl": sorted(complaints, key=lambda x: x.complaint_id),
        "alerts.jsonl": sorted(alerts, key=lambda x: x.alert_id),
    }


def _env_readings(rng: random.Random) -> list[EnvReading]:
    out: list[EnvReading] = []
    start = datetime.fromisoformat("2026-06-01T08:00:00+00:00")
    for room in ROOMS:
        for week in range(0, 24, 2):
            n = len(out) + 1
            out.append(EnvReading(
                reading_id=f"ENV-{n:05d}", room_id=room, taken_at=start + timedelta(weeks=week),
                kind=ReadingKind.SURFACE, value=float(rng.randint(0, 3)), action_level_exceeded=False))
    return out


def dump(records: dict[str, list[Any]], out_dir: Path) -> None:
    assert list(records) == list(UNIVERSE_FILES), "file set must match schema.UNIVERSE_FILES"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in records.items():
        lines = [json.dumps(r.model_dump(mode="json"), sort_keys=True, ensure_ascii=True) for r in rows]
        (out_dir / name).write_bytes(("\n".join(lines) + "\n").encode())


def main() -> None:
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    specs = _load_specs(ROOT / cfg["paths"]["scenarios"])
    dump(build_records(specs, cfg["universe"]["seed"]), ROOT / cfg["paths"]["universe"])


if __name__ == "__main__":
    main()
