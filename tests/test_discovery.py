import sqlite3
import unittest
from dataclasses import replace
from datetime import date
from unittest.mock import Mock

from app.discovery.domain import Finding, Place, Report
from app.discovery.service import Discovery, ResearchError
from app.discovery.storage import SQLiteLeads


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
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        store = SQLiteLeads(db)
        error = ResearchError("provider unavailable")
        research = Mock(side_effect=[error, self.report])
        discovery = Discovery(store, research, self.today)
        places = [replace(self.place, id="2"), self.place, self.place]
        self.assertEqual(list(discovery.run(places, 3)), [error, self.report])
        retry = Discovery(SQLiteLeads(db), research, self.today)
        self.assertEqual(list(retry.run([self.place], 3)), [])
        self.assertEqual(research.call_count, 2)
        self.assertFalse(store.insert(self.report))
