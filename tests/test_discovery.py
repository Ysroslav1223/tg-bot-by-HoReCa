import os
import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import Mock
from uuid import uuid4

import psycopg

from app.discovery.domain import Finding, Place, Report, ReviewOutcome
from app.discovery.service import Discovery, ResearchError
from app.discovery.storage import PostgresLeads, serialize


class DiscoveryTests(unittest.TestCase):
    today = date(2024, 8, 31)
    place = Place("1", "Cafe", "Main 1")
    report = Report(place, "Opening", ["https://example.org"],
                    Finding(date(2024, 2, 29), True, None, None, None))

    def test_six_month_window_includes_leap_day(self):
        self.assertTrue(self.report.qualifies(self.today))
        for opened in (None, date(2024, 2, 28), date(2024, 9, 1)):
            with self.subTest(opened=opened):
                finding = replace(self.report.finding, opened=opened)
                self.assertFalse(replace(self.report, finding=finding).qualifies(self.today))

    def test_requires_source_and_new_location(self):
        self.assertFalse(replace(self.report, sources=[]).qualifies(self.today))
        reopening = replace(self.report.finding, new_location=False)
        self.assertFalse(replace(self.report, finding=reopening).qualifies(self.today))

    def test_failed_card_does_not_block_next_or_duplicate_existing_lead(self):
        store = Mock()
        failed, saved = uuid4(), uuid4()
        other = Place("2", "Another", "Main 2")
        store.prepare.return_value = [(failed, other), (saved, self.place)]
        error = ResearchError("provider unavailable")
        research = Mock(side_effect=[error, self.report])
        discovery = Discovery(store, research, self.today)
        results = list(discovery.run([other, self.place, self.place], 3))
        self.assertEqual(results, [error, self.report])
        store.prepare.assert_called_once_with([[other], [self.place, self.place]], 3)
        store.finish.assert_any_call(failed, None)
        store.finish.assert_called_with(saved, self.report)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
class StorageTests(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["TEST_DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.db.execute("CREATE SCHEMA discovery_test")
        self.db.execute("SET LOCAL search_path TO discovery_test")
        self.report = DiscoveryTests.report

    def test_migrate_and_store_partial_month(self):
        from app.discovery.domain import Category
        PostgresLeads(self.db, demo=False)
        self.db.execute("""ALTER TABLE organizations DROP CONSTRAINT organizations_status_check,
                         ADD CONSTRAINT organizations_status_check CHECK (status IN
                         ('NEW','RESEARCHING','INCOMPLETE','CONFLICT','VERIFIED','REJECTED'))""")
        store = PostgresLeads(self.db, demo=False)
        [(org, _)] = store.prepare([[self.report.place]], 1)
        finding = replace(self.report.finding, opened=None, opening_month="2024-06", category=Category.CAFE)
        self.assertTrue(store.finish(org, replace(self.report, finding=finding, probable=True)))
        self.assertEqual(self.db.execute("""
            SELECT o.status, o.opening_date, o.payload #>> '{finding,opening_month}', c.processing_status
            FROM organizations o JOIN incoming_candidates c ON c.organization_id=o.id
        """).fetchone(), ("PROBABLE", None, "2024-06", "PROBABLE"))
        self.assertFalse(list(store.prepare([[self.report.place]], 1)))

    def test_candidate_status_tracks_each_attempt_separately(self):
        store = PostgresLeads(self.db, demo=False)
        [(org, _)] = store.prepare([[self.report.place]], 1)
        self.assertFalse(store.finish(org, None))
        [(retry, _)] = store.prepare([[self.report.place]], 1)
        self.assertEqual(retry, org)
        self.assertTrue(store.finish(retry, self.report))
        self.assertCountEqual(self.db.execute(
            "SELECT processing_status FROM incoming_candidates"
        ).fetchall(), [("INCOMPLETE",), ("VERIFIED",)])

    def test_only_new_information_reopens_conflict(self):
        store = PostgresLeads(self.db, demo=False)
        place = self.report.place
        [(org, _)] = store.prepare([[place]], 1)
        self.assertFalse(store.finish(org, ReviewOutcome.CONFLICT))
        self.assertEqual(self.db.execute("SELECT status FROM organizations").fetchone(), ("CONFLICT",))
        self.assertFalse(list(store.prepare([[place]], 1)))
        [(retry, candidate)] = store.prepare([[replace(place, phone="123")]], 1)
        self.assertEqual(retry, org)
        self.assertEqual(len(candidate.versions), 2)

    def test_review_outcomes_are_not_delivered(self):
        store = PostgresLeads(self.db, demo=False)
        old = replace(self.report.finding, opened=date(2024, 2, 28))
        cases = [
            (ReviewOutcome.CONFLICT, "CONFLICT"),
            (replace(self.report, finding=old), "REJECTED"),
            (replace(self.report, finding=old, sources=[]), "INCOMPLETE"),
            (replace(self.report, finding=replace(old, opened=date(2024, 9, 1))), "INCOMPLETE"),
            (None, "INCOMPLETE"),
        ]
        for i, (result, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                place = replace(self.report.place, id=str(i), address=f"Main {i}")
                discovery = Discovery(store, Mock(return_value=result), DiscoveryTests.today)
                self.assertEqual(list(discovery.run([place], 1)), [])
                self.assertEqual(self.db.execute("""
                    SELECT o.status, c.processing_status FROM incoming_candidates c
                    JOIN organizations o ON o.id=c.organization_id WHERE c.external_id=%s
                """, (str(i),)).fetchall(), [(expected, expected)])

    def test_diagnostics_do_not_replace_organization_status(self):
        store = PostgresLeads(self.db, demo=False)
        for i, (result, status, diagnostic) in enumerate([
            (ReviewOutcome.CONFLICT, "CONFLICT", "CONFLICT"),
            (ReviewOutcome.REJECTED, "REJECTED", "REJECTED"),
            (ResearchError("provider unavailable", status="API_ERROR"), "INCOMPLETE", "API_ERROR"),
        ]):
            place = Place(str(i), "Coffee", f"Street {i}")
            discovery = Discovery(store, Mock(side_effect=[result]), DiscoveryTests.today, diagnostics=True)
            self.assertFalse(any(isinstance(r, Report) for r in discovery.run([place], 1)))
            self.assertEqual(self.db.execute("""
                SELECT o.status, c.processing_status, v.status, length(v.explanation)>0
                FROM organizations o JOIN incoming_candidates c ON c.organization_id=o.id
                JOIN verification_results v ON v.organization_id=o.id
                WHERE c.external_id=%s AND v.field_name='discovery'
            """, (str(i),)).fetchall(), [(status, status, diagnostic, True)])

    def test_batch_and_persistent_identity(self):
        store = PostgresLeads(self.db, demo=False)
        place = self.report.place
        news = replace(place, id="42", source_type="NEWS")
        telegram = replace(place, id="post", source_type="TELEGRAM")
        research = Mock(return_value=self.report)
        discovery = Discovery(store, research, DiscoveryTests.today)
        self.assertEqual(list(discovery.run([place, news, telegram], 1)), [self.report])
        self.assertEqual(list(discovery.run([replace(news, id="43")], 1)), [])
        research.assert_called_once()
        self.assertEqual(self.db.execute("SELECT count(*) FROM incoming_candidates").fetchone()[0], 4)
        counts = self.db.execute("""
            SELECT count(*), count(DISTINCT organization_id) FROM organization_sources
            WHERE external_id IS NOT NULL
        """).fetchone()
        self.assertEqual(counts, (4, 1))
        with self.assertRaises(psycopg.errors.RaiseException), self.db.transaction():
            self.db.execute("UPDATE organizations SET id=gen_random_uuid()")
        demo = PostgresLeads(self.db, demo=True)
        self.assertEqual(len(list(demo.prepare([[place]], 1))), 1)

    def test_legacy_migration(self):
        self.db.execute("CREATE TABLE horeca_leads (demo bool, place_id text, payload jsonb, created_at timestamptz)")
        self.db.execute("INSERT INTO horeca_leads VALUES (false,'1',%s::jsonb,now())",
                        (serialize(self.report),))
        for _ in range(2):
            store = PostgresLeads(self.db, demo=False)
            self.assertEqual(list(store.prepare([[self.report.place]], 1)), [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM organizations").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM horeca_leads_backup").fetchone()[0], 1)

    def test_shared_phone_does_not_bind_another_map_id_on_later_import(self):
        store = PostgresLeads(self.db, demo=False)
        first = Place("a", "Coffee", "Street 1", "123")
        partial = replace(first, id="b", address="")
        [(original, _)] = store.prepare([[first]], 1)
        self.assertFalse(list(store.prepare([[partial]], 1)))
        self.assertEqual(self.db.execute("""
            SELECT organization_id, processing_status FROM incoming_candidates WHERE external_id='b'
        """).fetchall(), [(None, "CONFLICT")])
        self.assertEqual(self.db.execute("SELECT id FROM organizations").fetchall(), [(original,)])
        [(second, _)] = store.prepare([[replace(partial, address="Street 2")]], 1)
        self.assertNotEqual(original, second)

    def test_same_batch_conflicting_map_phones_do_not_create_duplicate(self):
        store = PostgresLeads(self.db, demo=False)
        first = Place("a", "Coffee", "Street 1", "123")
        other = replace(first, id="b", phone="456")
        [(original, _)] = store.prepare([[first], [other]], 2)
        self.assertEqual(self.db.execute("SELECT id FROM organizations").fetchall(), [(original,)])
        self.assertEqual(self.db.execute("""
            SELECT organization_id, processing_status FROM incoming_candidates WHERE external_id='b'
        """).fetchall(), [(None, "CONFLICT")])

    def test_ambiguous_branch_and_retry(self):
        store = PostgresLeads(self.db, demo=False)
        first = Place("a", "Coffee", "Street 1", "123")
        second = replace(first, id="b", address="Street 2")
        partial = replace(first, id="c", address="")
        jobs = list(store.prepare([[first], [second], [partial]], 1))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.db.execute("""
            SELECT processing_status FROM incoming_candidates WHERE external_id='c'
        """).fetchone()[0], "CONFLICT")
        store.finish(jobs[0][0], None)
        self.assertEqual(len(list(store.prepare([[first], [second]], 2))), 2)


    def test_full_batch_before_research_and_cross_source_repeat(self):
        store = PostgresLeads(self.db, demo=False)
        places = [Place(str(i), f"Cafe {i}", f"Main {i}", source_type=source)
                  for source in ("DGIS", "TELEGRAM", "NEWS") for i in range(50)]

        def research(place):
            total = self.db.execute("SELECT count(*) FROM incoming_candidates").fetchone()[0]
            self.assertEqual(total, 150)
            return replace(self.report, place=place)

        discovery = Discovery(store, research, DiscoveryTests.today)
        self.assertEqual(len(list(discovery.run(places, 50))), 50)
        self.assertEqual(discovery.checked, 50)
        other = Place("article", "Cafe 12", "Main 12", source_type="NEWS")
        self.assertEqual(list(store.prepare([[other]], 1)), [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM organizations").fetchone()[0], 50)


    def test_change_rechecks_same_uuid_with_all_versions(self):
        store = PostgresLeads(self.db, demo=False)
        old = replace(self.report.place, phone="111")
        fresh = replace(old, id="post", source_type="TELEGRAM", phone="222",
                        published_at="2026-12-01", excerpt="Новый телефон 222")
        [(org, _)] = store.prepare([[old]], 1)
        self.assertTrue(store.finish(org, replace(self.report, place=old)))
        [(updated, candidate)] = store.prepare([[fresh]], 1)
        self.assertEqual(updated, org)
        self.assertEqual({v["source_type"] for v in candidate.versions},
                         {"DGIS", "TELEGRAM", "PREVIOUS"})
        self.assertTrue(store.finish(org, replace(self.report, place=fresh)))
        self.assertEqual(self.db.execute("SELECT id,phone FROM organizations").fetchall(), [(org, "222")])
        self.assertFalse(list(store.prepare([[old, fresh]], 1)))

    def test_incomplete_identity_is_not_an_organization(self):
        store = PostgresLeads(self.db, demo=False)
        self.assertFalse(list(store.prepare([[Place("post", "Север", source_type="TELEGRAM")]], 1)))
        self.assertEqual(self.db.execute("SELECT count(*) FROM organizations").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT processing_status FROM incoming_candidates").fetchone()[0],
                         "INCOMPLETE")

    def test_stale_worker_cannot_overwrite_new_claim(self):
        store = PostgresLeads(self.db, demo=False)
        other = PostgresLeads(self.db, demo=False)
        [(org, _)] = store.prepare([[self.report.place]], 1)
        [(new_id, _)] = other.prepare([[replace(self.report.place, phone="333")]], 1)
        self.assertEqual(org, new_id)
        self.assertFalse(store.finish(org, self.report))
        self.assertCountEqual(self.db.execute(
            "SELECT processing_status FROM incoming_candidates"
        ).fetchall(), [("SUPERSEDED",), ("QUEUED",)])
        self.assertTrue(other.finish(org, self.report))

    def test_conflicting_categories_keep_one_uuid_and_separate_source_labels(self):
        from app.discovery.domain import Category

        store = PostgresLeads(self.db, demo=False)
        cafe = replace(self.report.place, category=Category.CAFE)
        restaurant = replace(cafe, id="post", source_type="TELEGRAM", category=Category.RESTAURANT)
        [(org, _)] = store.prepare([[cafe, restaurant]], 1)
        result = replace(self.report, place=cafe, finding=replace(self.report.finding, category=Category.CAFE))
        self.assertTrue(store.finish(org, result))
        self.assertEqual(self.db.execute("SELECT id, category FROM organizations").fetchall(),
                         [(org, "Кафе")])
        labels = self.db.execute("SELECT category FROM organization_sources WHERE category IS NOT NULL")
        self.assertEqual(set(labels.fetchall()), {("Кафе",), ("Рестораны",)})
