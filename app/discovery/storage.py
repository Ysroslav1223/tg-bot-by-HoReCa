import json
from dataclasses import asdict

import psycopg

from .domain import Report


def serialize(report: Report) -> str:
    return json.dumps(asdict(report), ensure_ascii=False, default=str)


class PostgresLeads:
    def __init__(self, db: psycopg.Connection, *, demo: bool):
        self.db = db
        self.demo = demo
        db.execute("""
            CREATE TABLE IF NOT EXISTS horeca_leads (
                demo BOOLEAN NOT NULL,
                place_id TEXT NOT NULL,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                PRIMARY KEY (demo, place_id)
            )
        """)

    def contains(self, key: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM horeca_leads WHERE demo = %s AND place_id = %s",
            (self.demo, key),
        ).fetchone()
        return row is not None

    def insert(self, report: Report) -> bool:
        result = self.db.execute(
            """INSERT INTO horeca_leads (demo, place_id, payload)
               VALUES (%s, %s, %s::jsonb)
               ON CONFLICT (demo, place_id) DO NOTHING""",
            (self.demo, report.place.id, serialize(report)),
        )
        return result.rowcount == 1
