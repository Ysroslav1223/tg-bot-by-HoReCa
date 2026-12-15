import json
import sqlite3
from dataclasses import asdict

from .domain import Report


def serialize(report: Report) -> str:
    return json.dumps(asdict(report), ensure_ascii=False, default=str)


class SQLiteLeads:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.execute("CREATE TABLE IF NOT EXISTS leads (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")

    def contains(self, key: str) -> bool:
        row = self.db.execute("SELECT 1 FROM leads WHERE id=?", (key,)).fetchone()
        return row is not None

    def insert(self, report: Report) -> bool:
        with self.db:
            result = self.db.execute(
                "INSERT INTO leads VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
                (report.place.id, serialize(report)),
            )
        return result.rowcount == 1
