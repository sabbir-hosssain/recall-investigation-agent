"""Build data/universe/*.jsonl from data/scenarios/*.yaml. Deterministic: seed from config.toml, no clocks, sorted input.

Run: `python -m data.generator.build` (or `make universe`). The specs place the edges (lot -> batch -> dispense ->
patient); this module only fills in the rest (names, operators, readings, ...). Everything is synthetic.
"""

from __future__ import annotations

import json
import random
import tomllib
from datetime import UTC, datetime, timedelta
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
SITE_ID = "SITE-1"  # home site of the scenario-spec patients (SH North)
SITES = [("SITE-1", SiteName.NORTH, "OH"), ("SITE-2", SiteName.CENTRAL, "IN"), ("SITE-3", SiteName.SOUTH, "KY")]
ROOMS = {"SITE-1": ["RM-1-1", "RM-1-2"], "SITE-2": ["RM-2-1", "RM-2-2", "RM-2-3"], "SITE-3": ["RM-3-1", "RM-3-2"]}
# Background volume (S2.1). Filler IDs start high so scenario specs keep the low ranges.
N_FILLER_LOTS, N_FILLER_BATCHES, N_FILLER_DISPENSES, N_FILLER_PATIENTS = 32, 52, 280, 130
FILLER_LOT0, FILLER_BATCH0, FILLER_PATIENT0 = 500, 500, 500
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
    """Spec timestamps may omit the zone (then UTC)."""
    ts = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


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
                coa=CoA(assay_pct=lot["assay_pct"], identity_pass=lot.get("identity_pass", True), notes=lot.get("notes", "")),
                status=lot["status"],
            )
        for b in spec["batches"]:
            op, ver = rng.sample(range(1, 6), 2)
            op = int(b["operator_id"].split("-")[1]) if "operator_id" in b else op
            batches[b["batch_id"]] = Batch(
                batch_id=b["batch_id"], site_id=f"SITE-{b['room_id'].split('-')[1]}", room_id=b["room_id"], formula_id=b["formula_id"],
                formula_version="1.0", compounded_at=_ts(b["compounded_at"]), operator_id=f"OP-{op:02d}",
                verifier_id=f"OP-{ver:02d}", equipment_ids=[f"EQ-{rng.randint(1, 4):03d}"],
                ingredient_lot_ids=b["lots"], quantity_made=float(rng.choice([120, 240, 480])),
                record_status=RecordStatus(b.get("record_status", "complete")), deviations=b.get("deviations", []),
            )
            for d in b["dispenses"]:
                n = len(dispenses) + 1
                dispense_id = f"D-{n:05d}"
                if "dispense_id" in d and d["dispense_id"] != dispense_id:
                    raise ValueError(f"spec {spec['scenario_id']}: {d['dispense_id']} would be {dispense_id}")
                pid = d["patient_id"]
                if pid not in patients:
                    k = _patient_no(pid)
                    drawn = rng.choice(list(Channel))  # always drawn, so an explicit channel doesn't shift the stream
                    home = d.get("home_site_id", SITE_ID)
                    suffix = f"-{k:03d}" if k >= len(FIRST) else ""  # first/last pairs repeat every 20 patients
                    patients[pid] = Patient(
                        patient_id=pid, name=f"{FIRST[k % len(FIRST)]} {LAST[(k * 7) % len(LAST)]}{suffix}",
                        home_site_id=home, channel=Channel(d["channel"]) if "channel" in d else drawn,
                        state=next(st for i, _, st in SITES if i == home),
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

    _add_filler(random.Random(seed + 1), lots, batches, dispenses, patients, ROOT / "data" / "formulas")
    suppliers = [Supplier(supplier_id=f"SUP-{c}", name=s) for c, s in zip("ABCD", SupplierName, strict=True)]
    readings = _env_readings(rng)
    for spec in specs:  # excursions (and any other readings) a spec places by hand follow the routine ones
        for e in spec.get("env_readings", []):
            readings.append(EnvReading(
                reading_id=f"ENV-{len(readings) + 1:05d}", room_id=e["room_id"], taken_at=_ts(e["taken_at"]),
                kind=ReadingKind(e["kind"]), value=float(e["value"]), action_level_exceeded=bool(e["exceeded"])))
    return {
        "sites.jsonl": [Site(site_id=i, name=n, state=st) for i, n, st in SITES],
        "rooms.jsonl": [Room(room_id=r, site_id=i) for i, rs in ROOMS.items() for r in rs],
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
    kinds = list(ReadingKind)
    for room in [r for rs in ROOMS.values() for r in rs]:
        for week in range(0, 24, 2):
            n = len(out) + 1
            kind = ReadingKind.SURFACE if room in ROOMS["SITE-1"] else kinds[(n + week) % len(kinds)]
            out.append(EnvReading(
                reading_id=f"ENV-{n:05d}", room_id=room, taken_at=start + timedelta(weeks=week),
                kind=kind, value=float(rng.randint(0, 3)), action_level_exceeded=False))
    return out


def _formula_ingredients(formulas_dir: Path) -> dict[str, list[str]]:
    return {p.stem: [i["name"] for i in yaml.safe_load(p.read_text())["ingredients"]]
            for p in sorted(formulas_dir.glob("SHF-*.yaml"))}


def _add_filler(
    rng: random.Random, lots: dict[str, IngredientLot], batches: dict[str, Batch], dispenses: list[Dispense],
    patients: dict[str, Patient], formulas_dir: Path,
) -> None:
    """Background volume: released in-spec lots no scenario traces, batches built only from them, and dispenses
    spread over sites and channels (patients served by a site other than their home site included)."""
    formulas = _formula_ingredients(formulas_dir)
    names = sorted({n for ings in formulas.values() for n in ings})
    by_ing: dict[str, list[str]] = {n: [] for n in names}
    base = datetime.fromisoformat("2026-03-01T00:00:00+00:00")
    for k in range(N_FILLER_LOTS):
        ing, lot_id = names[k % len(names)], f"LOT-{FILLER_LOT0 + k:04d}"
        received = (base + timedelta(days=rng.randint(0, 90))).date()
        lots[lot_id] = IngredientLot(
            lot_id=lot_id, ingredient=ing, supplier_id=f"SUP-{'ABCD'[rng.randrange(4)]}", received_on=received,
            expires_on=received + timedelta(days=365),
            coa=CoA(assay_pct=round(rng.uniform(98.0, 101.0), 1), identity_pass=True), status="released")
        by_ing[ing].append(lot_id)
    fids = sorted(formulas)
    site_ids = [s[0] for s in SITES]
    states = {s[0]: s[2] for s in SITES}
    pids = [f"PT-{FILLER_PATIENT0 + k:04d}" for k in range(N_FILLER_PATIENTS)]
    for k, pid in enumerate(pids):  # round-robin home site and channel so every combination appears
        home = site_ids[k % 3]
        patients[pid] = Patient(
            patient_id=pid, name=f"{FIRST[rng.randrange(len(FIRST))]} {LAST[rng.randrange(len(LAST))]}-{k:03d}",
            home_site_id=home, channel=list(Channel)[(k // 3) % 3], state=states[home])
    new_batches: list[str] = []
    for k in range(N_FILLER_BATCHES):
        bid, site = f"B-{FILLER_BATCH0 + k:05d}", site_ids[k % 3]
        fid = fids[rng.randrange(len(fids))]
        at = datetime.fromisoformat("2026-07-01T09:00:00+00:00") + timedelta(
            days=rng.randint(0, 120), hours=rng.randint(0, 8))
        op, ver = rng.sample(range(1, 6), 2)
        batches[bid] = Batch(
            batch_id=bid, site_id=site, room_id=rng.choice(ROOMS[site]), formula_id=fid, formula_version="1.0",
            compounded_at=at, operator_id=f"OP-{op:02d}", verifier_id=f"OP-{ver:02d}",
            equipment_ids=[f"EQ-{rng.randint(1, 4):03d}"],
            ingredient_lot_ids=[rng.choice(by_ing[n]) for n in formulas[fid]],
            quantity_made=float(rng.choice([120, 240, 480])), record_status=RecordStatus.COMPLETE)
        new_batches.append(bid)
    for k in range(N_FILLER_DISPENSES):
        bid = new_batches[k % len(new_batches)]
        n = len(dispenses) + 1
        pid = pids[k] if k < len(pids) else rng.choice(pids)  # first pass covers every patient
        dispenses.append(Dispense(
            dispense_id=f"D-{n:05d}", rx_id=f"RX-{n + 40000:05d}", patient_id=pid, batch_id=bid,
            quantity=float(rng.choice([30, 60, 120])),
            dispensed_at=batches[bid].compounded_at + timedelta(days=rng.randint(1, 5), minutes=rng.randint(0, 600)),
            prescriber=rng.choice(PRESCRIBERS), channel=patients[pid].channel))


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
