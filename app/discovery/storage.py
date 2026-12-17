import json
from dataclasses import asdict, replace
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .domain import Place, Report, ReviewOutcome
from .matching import branch_conflict, identity, matches, representative


def serialize(report: Report) -> str:
    return json.dumps(asdict(report), ensure_ascii=False, default=str)


def save_payload(db, organization_id, payload, timestamp=None):
    info = payload["finding"]
    # Preserve previously sourced contacts only for the same branch.
    if not info.get("manager"):
        row = db.execute("SELECT payload FROM organizations WHERE id=%s", (organization_id,)).fetchone()
        old = row[0] if row else None
        if old and old.get("public_contacts") and all(
            old["place"].get(k) == payload["place"].get(k) for k in ("name", "city", "address")
        ):
            payload["public_contacts"] = old["public_contacts"]
        if old and old.get("contact_source") and all(
            old["place"].get(k) == payload["place"].get(k) for k in ("name", "city", "address")
        ):
            payload["contact_source"] = old["contact_source"]
            for field in ("manager", "role", "business_contact"):
                info[field] = old["finding"].get(field)
    probable = payload.get("probable", False)
    place = payload["place"]
    db.execute("""
        UPDATE organizations SET name=%s,address=%s,phone=%s,city=%s WHERE id=%s
    """, (place["name"], place["address"], place.get("phone"), place.get("city"), organization_id))
    db.execute("""
        UPDATE organizations SET payload=%s, category=%s, opening_date=%s,
            status=%s, last_verified_at=coalesce(%s, now()), updated_at=coalesce(%s, now())
        WHERE id=%s
    """, (Jsonb(payload), info.get("category"), info["opened"],
          "PROBABLE" if probable else "VERIFIED", timestamp, timestamp, organization_id))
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
        VALUES (%s,%s,%s,%s,%s,%s,coalesce(%s,now()))
    """, (organization_id, "map_since" if payload.get("basis") == "DGIS" else "opening_hint" if payload.get("opening_hint") else
          ("opening_date" if info["opened"] else "opening_month"),
          Jsonb(info["opened"] or info.get("opening_month") or payload.get("opening_hint") or payload.get("map_since")), "PROBABLE" if probable else "CONFIRMED",
          payload.get("evidence", ""), source_ids, timestamp))
    if info.get("manager") and info.get("role"):
        # The report does not yet attribute a contact to an individual URL.
        db.execute("""
            INSERT INTO contacts (organization_id, full_name, position, business_contact)
            SELECT %s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM contacts WHERE organization_id=%s
                AND full_name=%s AND position=%s AND business_contact IS NOT DISTINCT FROM %s)
        """, (organization_id, info["manager"], info["role"], info.get("business_contact")) * 2)


def initialize(db):
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(4802101)")
        if db.execute("SELECT to_regclass('organizations')").fetchone()[0]:
            check = db.execute("""
                SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid='organizations'::regclass AND conname='organizations_status_check'
            """).fetchone()
            if check and "'PROBABLE'" not in check[0]:
                db.execute("""
                    ALTER TABLE organizations DROP CONSTRAINT organizations_status_check,
                    ADD CONSTRAINT organizations_status_check CHECK (status IN
                    ('NEW','RESEARCHING','INCOMPLETE','CONFLICT','VERIFIED','PROBABLE','REJECTED'))
                """)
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


def same_information(left: Place, right: Place) -> bool:
    return (left.source_type, left.name, left.address, left.city, left.phone,
            left.excerpt, left.published_at, left.category, tuple(left.business_links)) == (
            right.source_type, right.name, right.address, right.city, right.phone,
            right.excerpt, right.published_at, right.category, tuple(right.business_links))


class PostgresLeads:
    def __init__(self, db: psycopg.Connection, *, demo: bool, refresh_since=None):
        self.refresh_since = refresh_since
        self.db = db
        self.demo = demo
        initialize(db)
        self.reservations = {}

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
        inserted = self.db.execute("""
            INSERT INTO organization_sources (organization_id,source_type,source_name,source_url,
                external_id,name,address,phone,city,raw_data,published_at,raw_text,category)
            SELECT %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
            WHERE NOT EXISTS (SELECT 1 FROM organization_sources WHERE organization_id=%s AND raw_data=%s)
        """, (org, place.source_type, place.source_name or place.source_type, place.source_url or None,
              place.id or None, place.name, place.address, place.phone, place.city, raw,
              place.published_at or None, place.excerpt, place.category, org, raw))
        return inserted.rowcount == 1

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
            changed = set()
            for group in groups:
                place = representative(group)
                ids = set()
                for item in group:
                    ids.update(aliases.get((item.source_type, item.id), ()))
                conflict = False
                if not ids:
                    ids = {org for org, saved in known.items() if matches(place, saved)}
                    conflict = any(branch_conflict(item, old) for org in ids
                                   for old in previous.get(org, ()) for item in group)
                insufficient = not place.name or sum(bool(v) for v in identity(place)[:3]) < 2
                if conflict or len(ids) > 1 or (not ids and insufficient):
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
                # Compare organization details separately from individual map IDs.
                known[org] = replace(place, id="")
                candidates[org] = place
                for item in group:
                    if item.id and item.source_type in {"DGIS", "YANDEX_MAPS"}:
                        aliases.setdefault((item.source_type, item.id), set()).add(org)
                    if self._record(batch, item, org, "MATCHED"):
                        records = previous.setdefault(org, [])
                        if not any(same_information(item, old) for old in records):
                            changed.add(org)
                        records.append(item)

            # A new claim invalidates an in-flight decision based on an older snapshot.
            self.db.execute("""
                UPDATE organizations SET status='NEW', updated_at=now()
                WHERE id=ANY(%s) AND status IN ('VERIFIED','PROBABLE','RESEARCHING','CONFLICT','REJECTED')
            """, (list(changed),))

            # Recheck undated map results as the six-month window advances.
            if self.refresh_since:
                self.db.execute("""
                    UPDATE organizations SET status='NEW', updated_at=now()
                    WHERE id=ANY(%s) AND status IN ('VERIFIED','PROBABLE')
                      AND payload #>> '{finding,opened}' IS NULL
                      AND payload #>> '{finding,opening_month}' IS NULL
                      AND coalesce(payload->>'basis','') <> 'TELEGRAM'
                      AND payload->>'map_since' IS DISTINCT FROM %s
                """, (list(candidates), self.refresh_since.isoformat()))

            # Process unseen candidates before retries so failures cannot exhaust every run.
            paired = [org for org in changed if
                      {"DGIS", "TELEGRAM"} <= {r.source_type for r in previous[org]}]
            jobs = self.db.execute("""
                SELECT id,payload FROM organizations
                WHERE id=ANY(%s) AND (status IN ('NEW','INCOMPLETE') OR
                    (status='RESEARCHING' AND updated_at < now() - interval '1 hour'))
                ORDER BY (id = ANY(%s)) DESC, (status='NEW') DESC, updated_at, array_position(%s::uuid[], id)
                LIMIT %s FOR UPDATE
            """, (list(candidates), paired, list(candidates), limit))
            for org, payload in jobs:
                versions = [asdict(item) for item in previous.get(org, [])]
                versions.sort(key=lambda item: json.dumps(item, sort_keys=True))
                if payload:
                    versions.append({"source_type": "PREVIOUS", "place": payload["place"],
                                     "finding": payload["finding"], "sources": payload["sources"]})
                pending[org] = replace(candidates[org], versions=tuple(versions))
            reservations = self.db.execute("""
                UPDATE organizations SET status='RESEARCHING',updated_at=clock_timestamp()
                WHERE id=ANY(%s) RETURNING id, updated_at
            """, (list(pending),))
            self.reservations.update(reservations.fetchall())
            # An updated claim or an expired reservation invalidates the prior queue entry.
            self.db.execute("""
                UPDATE incoming_candidates SET processing_status='SUPERSEDED'
                WHERE processing_status='QUEUED' AND organization_id=ANY(%s)
            """, (list(changed.union(pending)),))
            self.db.execute("""
                UPDATE incoming_candidates SET processing_status='QUEUED'
                WHERE batch_id=%s AND organization_id=ANY(%s)
            """, (batch, list(pending)))
        return pending.items()

    def finish(self, org: UUID, report: Report | ReviewOutcome | None, *, diagnostic=None) -> bool:
        status = report.value if isinstance(report, ReviewOutcome) else "INCOMPLETE"
        with self.db.transaction():
            updated = self.db.execute("""
                UPDATE organizations SET status=%s,updated_at=now()
                WHERE id=%s AND status='RESEARCHING' AND updated_at=%s
            """, (status, org, self.reservations.get(org)))
            if not updated.rowcount:
                return False
            if diagnostic:
                diagnostic_status, reason = diagnostic
                self.db.execute("""
                    INSERT INTO verification_results
                        (organization_id,field_name,status,explanation,source_ids)
                    VALUES (%s,'discovery',%s,%s,ARRAY[]::uuid[])
                """, (org, diagnostic_status, reason))
            self.db.execute("""
                UPDATE incoming_candidates SET processing_status=%s
                WHERE organization_id=%s AND processing_status='QUEUED'
            """, (("PROBABLE" if report.probable else "VERIFIED") if isinstance(report, Report) else status, org))
            if not isinstance(report, Report):
                return False
            clean = replace(report, place=replace(report.place, versions=()))
            save_payload(self.db, org, json.loads(serialize(clean)))
            return True
