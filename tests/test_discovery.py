import os
import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import Mock

import psycopg

from app.discovery.domain import Finding, Place, Report
from app.discovery.service import Discovery, ResearchError
from app.discovery.storage import PostgresLeads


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
        store.contains.side_effect = [False, False, True]
        store.insert.return_value = True
        error = ResearchError("provider unavailable")
        research = Mock(side_effect=[error, self.report])
        discovery = Discovery(store, research, self.today)
        places = [replace(self.place, id="2"), self.place, self.place]
        self.assertEqual(list(discovery.run(places, 3)), [error, self.report])
        retry = Discovery(store, research, self.today)
        self.assertEqual(list(retry.run([self.place], 3)), [])
        self.assertEqual(research.call_count, 2)
        store.insert.assert_called_once_with(self.report)

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
    def test_postgres_deduplication_and_demo_isolation(self):
        with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db:
            with db.transaction(force_rollback=True):
                db.execute("CREATE SCHEMA discovery_test")
                db.execute("SET LOCAL search_path TO discovery_test")
                live = PostgresLeads(db, demo=False)
                demo = PostgresLeads(db, demo=True)
                self.assertTrue(live.insert(self.report))
                self.assertTrue(live.contains(self.place.id))
                self.assertFalse(live.insert(self.report))
                self.assertFalse(demo.contains(self.place.id))
                self.assertTrue(demo.insert(self.report))
                row = db.execute("SELECT payload FROM horeca_leads WHERE NOT demo").fetchone()
                self.assertEqual(row[0]["finding"]["opened"], "2024-02-29")
