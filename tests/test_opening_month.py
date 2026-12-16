import json
import os
import unittest
from datetime import date
from unittest.mock import Mock

import psycopg

from app.bot.delivery import format_card
from app.discovery.domain import Category, Place, ReviewOutcome
from app.discovery.research import ReconciledFinding, build_graph, venue_query
from app.discovery.service import Discovery, IncompleteResearch
from app.discovery.storage import PostgresLeads, serialize


TODAY = date(2026, 12, 16)
NEWS = "https://local.example/news"
MAP = "https://2gis.ru/firm/123"
POST = Place("article", "Север", "Мира 1", city="Калининград", source_type="WEB",
             source_url=NEWS, excerpt="Ресторан Север, Мира 1, открылся в октябре 2026 года.")
CARD = Place("123", "Север", "Мира 1", city="Калининград", category=Category.RESTAURANT)


def research_with_map(*, card=CARD, conflict=False, month="2026-10", post=POST):
    model = Mock()
    model.with_structured_output.return_value.invoke.return_value = ReconciledFinding(
        category=Category.RESTAURANT, opening_sources=[NEWS], independent=True,
        unresolved_conflict=conflict, opened=None, opening_month=month, confirmed_city="Калининград",
        opening_quote=post.excerpt, operating_quote=None, reason=None, new_location=True,
        manager=None, role=None, business_contact=None, confirmed_name=post.name,
        confirmed_address=post.address, confirmed_phone=None, contact_source=None,
        official_opening_source=None, operating_source=MAP,
    )
    lookup = Mock(return_value=[card] if card else [])
    research = build_graph(model, today=TODAY, search=Mock(return_value={}),
                           diagnostics=True, maps_lookup=lookup, search_contacts=False)
    return research, lookup


class OpeningMonthTest(unittest.TestCase):
    def test_search_query_targets_the_exact_branch(self):
        target = vars(Place("1", "Чачапури, ресторан", "улица Согласия, 1", city="Калининград"))
        self.assertEqual(venue_query(target, "официальный сайт открытие открылся"),
                         '"Чачапури" "Калининград" "Согласия, 1" официальный сайт открытие открылся')

    def test_single_article_gets_corroborating_map_card_on_retry(self):
        research, lookup = research_with_map()
        report = research(POST)
        lookup.assert_called_once_with(POST)
        self.assertCountEqual(report.sources, [NEWS, MAP])
        self.assertTrue(report.qualifies(TODAY))
        self.assertIsNone(report.finding.opened)
        self.assertEqual(report.finding.opening_month, "2026-10")
        self.assertEqual(json.loads(report.evidence)["opening_evidence"],
                         {"url": NEWS, "quote": POST.excerpt})
        self.assertIn("Открытие · октябрь 2026", format_card(json.loads(serialize(report))))

    def test_existing_map_version_avoids_targeted_lookup(self):
        research, lookup = research_with_map()
        point = Place(**{**vars(POST), "versions": (vars(CARD),)})
        self.assertTrue(research(point).qualifies(TODAY))
        lookup.assert_not_called()

    def test_missing_map_or_wrong_branch_remains_incomplete(self):
        for card in (None, Place("123", "Север", "Мира 10", city="Калининград")):
            with self.subTest(card=card):
                research, _ = research_with_map(card=card)
                self.assertIsInstance(research(POST), IncompleteResearch)

    def test_explicit_conflict_is_retained(self):
        research, _ = research_with_map(conflict=True)
        self.assertIs(research(POST), ReviewOutcome.CONFLICT)

    def test_boundary_month_without_day_stays_incomplete(self):
        post = Place(**{**vars(POST), "excerpt": POST.excerpt.replace("октябре", "июне")})
        research, _ = research_with_map(month="2026-06", post=post)
        result = research(post)
        self.assertIsInstance(result, IncompleteResearch)
        self.assertIn("границу", result.reason)

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
    def test_verified_month_is_saved_without_inventing_a_date(self):
        with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db:
            with db.transaction(force_rollback=True):
                db.execute("CREATE SCHEMA month_verification_test")
                db.execute("SET LOCAL search_path TO month_verification_test")
                research, _ = research_with_map()
                flow = Discovery(PostgresLeads(db, demo=False), research, TODAY, diagnostics=True)
                [report] = list(flow.run([POST], 1))
                self.assertEqual(db.execute("""
                    SELECT status, opening_date, payload #>> '{finding,opening_month}'
                    FROM organizations
                """).fetchone(), ("VERIFIED", None, "2026-10"))
                self.assertEqual(db.execute("""
                    SELECT field_name, selected_value FROM verification_results
                """).fetchone(), ("opening_month", "2026-10"))
                self.assertIn("октябрь 2026", format_card(json.loads(serialize(report))))
