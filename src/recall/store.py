"""JSONL universe → in-memory SQLite store (SPEC §4).

Every file in `schema.UNIVERSE_FILES` is read from one directory, each line is validated with its `schema.py` model,
and the records go into one table per file (named after the file, e.g. `lots`). Each table has one column per model
field (lists and nested objects as JSON text) plus `_record`, the record's canonical JSON, which is what reads return.
`batch_lots` links each batch to its ingredient lots for tracing.

After loading, the connection is switched to `query_only`, so nothing can write to the store (TOOLS.md Convention 1).
The store knows nothing about tool conventions: the tools decide what to return.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from recall import schema

PRIMARY_KEYS: dict[str, str] = {
    "sites": "site_id",
    "rooms": "room_id",
    "suppliers": "supplier_id",
    "lots": "lot_id",
    "batches": "batch_id",
    "env_readings": "reading_id",
    "patients": "patient_id",
    "dispenses": "dispense_id",
    "complaints": "complaint_id",
    "alerts": "alert_id",
}
MODELS: dict[str, type[BaseModel]] = {name.removesuffix(".jsonl"): m for name, m in schema.UNIVERSE_FILES.items()}


class StoreLoadError(ValueError):
    """A universe file is missing, malformed, fails validation or repeats an ID."""


class Store:
    """Read-only, in-memory view of one universe directory."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def from_dir(cls, directory: str | Path) -> Store:
        directory = Path(directory)
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        for table, model in MODELS.items():
            _create_table(conn, table, model)
        conn.execute("CREATE TABLE batch_lots (batch_id TEXT NOT NULL, lot_id TEXT NOT NULL, "
                     "PRIMARY KEY (batch_id, lot_id))")
        conn.execute("CREATE INDEX batch_lots_lot ON batch_lots (lot_id)")
        for table in MODELS:
            for record in _read_file(directory, table):
                _insert(conn, table, record)
        conn.commit()
        conn.execute("PRAGMA query_only = ON")
        return cls(conn)

    # --- reads -------------------------------------------------------------------------------------------------

    @staticmethod
    def primary_key(table: str) -> str:
        return PRIMARY_KEYS[table]

    def get(self, table: str, record_id: str) -> BaseModel | None:
        pk = self.primary_key(table)
        row = self._conn.execute(f"SELECT _record FROM {table} WHERE {pk} = ?", (record_id,)).fetchone()
        return None if row is None else MODELS[table].model_validate_json(row["_record"])

    def select(self, table: str, where: str = "", params: Sequence[object] = ()) -> list[BaseModel]:
        """Records of `table` matching an SQL `where` clause (trusted, code-written), sorted by primary key."""
        pk = self.primary_key(table)
        clause = f" WHERE {where}" if where else ""
        rows = self._conn.execute(f"SELECT _record FROM {table}{clause} ORDER BY {pk}", tuple(params)).fetchall()
        return [MODELS[table].model_validate_json(r["_record"]) for r in rows]

    def count(self, table: str) -> int:
        self.primary_key(table)
        return self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def batch_ids_using_lots(self, lot_ids: Iterable[str]) -> list[str]:
        """IDs of every batch whose record lists any of `lot_ids`, whatever its record status, sorted."""
        lots = list(lot_ids)
        if not lots:
            return []
        marks = ",".join("?" * len(lots))
        rows = self._conn.execute(
            f"SELECT DISTINCT batch_id FROM batch_lots WHERE lot_id IN ({marks}) ORDER BY batch_id", lots).fetchall()
        return [r["batch_id"] for r in rows]

    def query(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        """Raw SQL for code-written queries. Writes fail: the connection is query-only."""
        return self._conn.execute(sql, tuple(params)).fetchall()

    def digest(self) -> str:
        """SHA-256 of the full store contents, for read-only proofs."""
        h = hashlib.sha256()
        for line in self._conn.iterdump():
            h.update(line.encode())
            h.update(b"\n")
        return h.hexdigest()


# --- loading ---------------------------------------------------------------------------------------------------


def _create_table(conn: sqlite3.Connection, table: str, model: type[BaseModel]) -> None:
    pk = PRIMARY_KEYS[table]
    cols = ", ".join(f"{f} {'TEXT PRIMARY KEY' if f == pk else ''}".strip() for f in model.model_fields)
    conn.execute(f"CREATE TABLE {table} ({cols}, _record TEXT NOT NULL)")


def _read_file(directory: Path, table: str) -> Iterable[BaseModel]:
    path = directory / f"{table}.jsonl"
    if not path.is_file():
        raise StoreLoadError(f"{path.name}: missing from {directory}")
    model = MODELS[table]
    with path.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                yield model.model_validate_json(line)
            except ValidationError as exc:
                raise StoreLoadError(f"{path.name}:{n}: {exc}") from exc


def _insert(conn: sqlite3.Connection, table: str, record: BaseModel) -> None:
    data = record.model_dump(mode="json")
    values = [json.dumps(v, sort_keys=True) if isinstance(v, list | dict) else v for v in data.values()]
    marks = ",".join("?" * (len(values) + 1))
    try:
        conn.execute(f"INSERT INTO {table} ({', '.join(data)}, _record) VALUES ({marks})",
                     [*values, json.dumps(data, sort_keys=True)])
    except sqlite3.IntegrityError as exc:
        raise StoreLoadError(f"{table}.jsonl: duplicate {PRIMARY_KEYS[table]} {data[PRIMARY_KEYS[table]]}") from exc
    if isinstance(record, schema.Batch):
        conn.executemany("INSERT INTO batch_lots (batch_id, lot_id) VALUES (?, ?)",
                         [(record.batch_id, lot) for lot in record.ingredient_lot_ids])
