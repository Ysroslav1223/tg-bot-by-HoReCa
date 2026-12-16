import json
from dataclasses import asdict
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .domain import Place, Report
from .matching import matches, representative


def serialize(report: Report) -> str:
    return json.dumps(asdict(report), ensure_ascii=False, default=str)


def save_payload(db, organization_id, payload, timestamp=None):
    info = payload["finding"]
    db.execute("""
        UPDATE organizations SET payload=%s, category=%s, opening_date=%s,
            status='VERIFIED', last_verified_at=coalesce(%s, now()), updated_at=coalesce(%s, now())
        WHERE id=%s
    """, (Jsonb(payload), info.get("category"), info["opened"], timestamp, timestamp, organization_id))
    source_ids = []
    for url in dict.fromkeys(payload.get("sources", [])):
        row = db.execute("""
            INSERT INTO organization_sources
                (organization_id, source_type, source_name, source_url, collected_at)
            VALUES (%s,'WEB',%s,%s,coalesce(%s,now())) RETURNING id
        """, (organization_id, url, url, timestamp)).fetchone()
        source_ids.append(row[0])
    db.execute("""
        INSERT INTO verification_results
            (organization_id, field_name, selected_value, status, explanation, source_ids, verified_at)
        VALUES (%s,'opening_date',%s,'CONFIRMED',%s,%s,coalesce(%s,now()))
    """, (organization_id, Jsonb(info["opened"]), payload.get("evidence", ""), source_ids, timestamp))
    if info.get("manager") and info.get("role"):
        # The report does not yet attribute a contact to an individual URL.
        db.execute("""
            INSERT INTO contacts (organization_id, full_name, position, business_contact)
            VALUES (%s,%s,%s,%s)
        """, (organization_id, info["manager"], info["role"], info.get("business_contact")))


def initialize(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(4802101)")
        if db.execute("SELECT to_regclass('organizations')").fetchone()[0]:
            return
        db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        if not db.execute("SELECT to_regclass('horeca_leads')").fetchone()[0]:
            return
        for demo, key, payload, created in db.execute(
            "SELECT demo, place_id, payload, created_at FROM horeca_leads"
        ):
            place = Place(**payload["place"])
            org = db.execute("""
                INSERT INTO organizations (demo,name,address,phone,city,created_at)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING id
            """, (demo, place.name, place.address, place.phone, place.city, created)).fetchone()[0]
            db.execute("""
                INSERT INTO organization_sources
                    (organization_id,source_type,source_name,external_id,name,address,raw_data,collected_at)
                VALUES (%s,'DGIS','DGIS',%s,%s,%s,%s,%s)
            """, (org, key, place.name, place.address, Jsonb(asdict(place)), created))
            save_payload(db, org, payload, created)
        db.execute("ALTER TABLE horeca_leads RENAME TO horeca_leads_backup")


class PostgresLeads:
    def __init__(self, db: psycopg.Connection, *, demo: bool):
        self.db = db
        self.demo = demo
        initialize(db)

    def _record(self, batch, place, org, status):
        raw = Jsonb(asdict(place))
        self.db.execute("""
            INSERT INTO incoming_candidates (batch_id,demo,organization_id,source_type,
                source_url,external_id,name,address,phone,city,raw_data,processing_status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (batch, self.demo, org, place.source_type, place.source_url or None,
              place.id or None, place.name, place.address, place.phone, place.city, raw, status))
        if org is None or not (place.id or place.source_url):
            return
        self.db.execute("""
            INSERT INTO organization_sources (organization_id,source_type,source_name,source_url,
                external_id,name,address,phone,city,raw_data)
            SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s
            WHERE NOT EXISTS (SELECT 1 FROM organization_sources WHERE organization_id=%s AND raw_data=%s)
        """, (org, place.source_type, place.source_name or place.source_type, place.source_url or None,
              place.id or None, place.name, place.address, place.phone, place.city, raw, org, raw))

    def prepare(self, groups: list[list[Place]], limit: int):
        batch = uuid4()
        pending = {}
        with self.db.transaction():
            # Serialize matching and reservation only. Network calls run after commit.
            self.db.execute("SELECT pg_advisory_xact_lock(4802102)")
            known = {row[0]: Place("", *row[1:]) for row in self.db.execute("""
                SELECT id,name,address,phone,city FROM organizations WHERE demo=%s
            """, (self.demo,))}
            aliases = {}
            previous = {}
            for org, kind, key, raw in self.db.execute("""
                SELECT s.organization_id,s.source_type,s.external_id,s.raw_data FROM organization_sources s
                JOIN organizations o ON o.id=s.organization_id
                WHERE o.demo=%s AND s.raw_data IS NOT NULL
            """, (self.demo,)):
                if kind in {"DGIS", "YANDEX_MAPS"} and key:
                    aliases.setdefault((kind, key), set()).add(org)
                previous.setdefault(org, []).append(Place(**raw))

            for org, records in previous.items():
                known[org] = representative([known[org], *records])

            candidates = {}
            for group in groups:
                place = representative(group)
                ids = set()
                for item in group:
                    ids.update(aliases.get((item.source_type, item.id), ()))
                if not ids:
                    ids = {org for org, saved in known.items() if matches(place, saved)}
                if len(ids) > 1 or (not ids and not place.name):
                    for item in group:
                        self._record(batch, item, None, "CONFLICT" if ids else "INCOMPLETE")
                    continue
                if ids:
                    org = ids.pop()
                    place = representative([place, known[org]])
                else:
                    org = self.db.execute("""
                        INSERT INTO organizations (demo,name,address,phone,city)
                        VALUES (%s,%s,%s,%s,%s) RETURNING id
                    """, (self.demo, place.name, place.address, place.phone, place.city)).fetchone()[0]
                known[org] = place
                candidates[org] = place
                for item in group:
                    if item.id and item.source_type in {"DGIS", "YANDEX_MAPS"}:
                        aliases.setdefault((item.source_type, item.id), set()).add(org)
                    self._record(batch, item, org, "MATCHED")

            # Process unseen candidates before retries so failures cannot exhaust every run.
            jobs = self.db.execute("""
                SELECT id FROM organizations
                WHERE id=ANY(%s) AND (status IN ('NEW','INCOMPLETE') OR
                    (status='RESEARCHING' AND updated_at < now() - interval '1 hour'))
                ORDER BY (status='NEW') DESC, updated_at, array_position(%s::uuid[], id)
                LIMIT %s FOR UPDATE
            """, (list(candidates), list(candidates), limit))
            for (org,) in jobs:
                pending[org] = candidates[org]
            self.db.execute("""
                UPDATE organizations SET status='RESEARCHING',updated_at=now() WHERE id=ANY(%s)
            """, (list(pending),))
            self.db.execute("""
                UPDATE incoming_candidates SET processing_status='QUEUED'
                WHERE batch_id=%s AND organization_id=ANY(%s)
            """, (batch, list(pending)))
        return pending.items()

    def finish(self, org: UUID, report: Report | None) -> bool:
        with self.db.transaction():
            updated = self.db.execute("""
                UPDATE organizations SET status='INCOMPLETE',updated_at=now()
                WHERE id=%s AND status='RESEARCHING'
            """, (org,))
            if not updated.rowcount or report is None:
                return False
            save_payload(self.db, org, json.loads(serialize(report)))
            return True
