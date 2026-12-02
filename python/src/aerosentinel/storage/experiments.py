"""SQLite experiment journal. Legacy observations and alerts keep their original scope."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import TypeVar

from aerosentinel_schemas import Contract
from aerosentinel_schemas.experiments import (
    CommandAcknowledgement,
    MissionEvent,
    RecordedObservation,
)

Document = TypeVar("Document", bound=Contract)


class ExperimentJournal:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.connection = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        if self.path != ":memory:":
            self.connection.execute("PRAGMA journal_mode=WAL")
        migration = Path(__file__).with_name("migrations") / "0002_experiments.sqlite.sql"
        self.connection.executescript(migration.read_text(encoding="utf-8"))

    @contextmanager
    def own_runtime(self) -> Iterator[None]:
        """Hold a process-crash-safe SQLite lock on a separate ownership file."""
        if self.path == ":memory:":
            yield
            return
        owner = sqlite3.connect(f"{self.path}.mission-owner", timeout=0)
        try:
            try:
                owner.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                raise RuntimeError("Another AeroSentinel process owns this experiment journal") from exc
            yield
        finally:
            owner.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self.lock, self.connection:
            yield

    def put(self, kind: str, document: Contract) -> None:
        self.connection.execute(
            "INSERT OR REPLACE INTO experiment_documents VALUES (?, ?, ?)",
            (kind, getattr(document, "id"), document.model_dump_json()),
        )

    def get(self, kind: str, key: str, model: type[Document]) -> Document | None:
        with self.lock:
            row = self.connection.execute(
                "SELECT payload FROM experiment_documents WHERE kind=? AND id=?", (kind, key)
            ).fetchone()
        return model.model_validate_json(row[0]) if row else None

    def list(self, kind: str, model: type[Document]) -> list[Document]:
        with self.lock:
            rows = self.connection.execute(
                "SELECT payload FROM experiment_documents WHERE kind=? ORDER BY rowid DESC", (kind,)
            ).fetchall()
        return [model.model_validate_json(row[0]) for row in rows]

    def command(self, acknowledgement: CommandAcknowledgement) -> None:
        item = acknowledgement.command
        self.connection.execute(
            "INSERT INTO experiment_commands VALUES (?, ?, ?) "
            "ON CONFLICT (run_id, id) DO UPDATE SET payload=excluded.payload",
            (item.run_id, item.id, acknowledgement.model_dump_json()),
        )

    def commands(self, run_id: str) -> list[CommandAcknowledgement]:
        with self.lock:
            rows = self.connection.execute(
                "SELECT payload FROM experiment_commands WHERE run_id=? ORDER BY rowid", (run_id,)
            ).fetchall()
        return [CommandAcknowledgement.model_validate_json(row[0]) for row in rows]

    def event(self, item: MissionEvent) -> None:
        self.connection.execute(
            "INSERT INTO experiment_events (run_id, sim_s, payload) VALUES (?, ?, ?)",
            (item.run_id, item.sim_s, item.model_dump_json()),
        )

    def events(
        self, run_id: str, through: float, *, kinds: tuple[str, ...] = (), latest: int | None = None,
    ) -> list[MissionEvent]:
        query = "SELECT payload FROM experiment_events WHERE run_id=? AND sim_s<=?"
        params: tuple[object, ...] = (run_id, through)
        if kinds:
            query += " AND json_extract(payload, '$.kind') IN (" + ", ".join("?" for _ in kinds) + ")"
            params += kinds
        if latest is None:
            query += " ORDER BY sim_s, sequence"
        else:
            query += " ORDER BY sim_s DESC, sequence DESC LIMIT ?"
            params += (latest,)
        with self.lock:
            rows = self.connection.execute(query, params).fetchall()
        if latest is not None:
            rows.reverse()
        return [MissionEvent.model_validate_json(row[0]) for row in rows]

    def observation(self, item: RecordedObservation) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO experiment_observations VALUES (?, ?, ?, ?)",
            (item.run_id, item.observation.id, item.available_sim_s, item.model_dump_json()),
        )

    def observations(self, run_id: str, through: float) -> list[RecordedObservation]:
        with self.lock:
            rows = self.connection.execute(
                "SELECT payload FROM experiment_observations WHERE run_id=? AND available_sim_s<=? "
                "ORDER BY available_sim_s, rowid", (run_id, through),
            ).fetchall()
        return [RecordedObservation.model_validate_json(row[0]) for row in rows]
