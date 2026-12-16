import os
import unittest
from datetime import date
from unittest.mock import AsyncMock, Mock, patch

from aiogram.types import Message

from app.bot.callbacks import MenuCb
from app.bot.handlers.menu import format_card, menu
from app.bot.keyboards import can_review, main_menu
from app.discovery.domain import Place, month_in_window
from app.discovery.research import ReconciledFinding, build_graph, probable_sources
from app.discovery.service import IncompleteResearch


TODAY = date(2026, 12, 16)
URL = "https://venue.example/news"


def investigate(*, official=True, text="Север, Мира 1 открылся в октябре 2026 года", **changes):
    facts = ReconciledFinding(
        opened=None, opening_month="2026-10", category="Кафе", independent=False,
        new_location=True, unresolved_conflict=False, manager="Test", role="CEO",
        business_contact="test@example.org", contact_source=URL,
        confirmed_name="Север", confirmed_address="Мира 1", confirmed_phone="111",
        opening_sources=[URL], official_opening_source=URL if official else None,
        media_sources=[] if official else [URL], operating_source=None)
    model = Mock()
    model.with_structured_output.return_value.invoke.return_value = facts.model_copy(update=changes)
    return build_graph(model, today=TODAY, diagnostics=True,
                       search=Mock(return_value={URL: {"text": text}}))


class Evidence(unittest.TestCase):
    def test_two_independent_indirect_reports(self):
        second = "https://press.example/news"
        facts = ReconciledFinding(
            category="Кафе", independent=True, new_location=True, unresolved_conflict=False,
            opened=None, opening_month="2026-10", confirmed_name="Север", confirmed_address="Мира 1",
            opening_sources=[URL, second], official_opening_source=None, operating_source=None,
            manager=None, role=None, business_contact=None, contact_source=None, confirmed_phone=None)
        place = Place("post", "Север", "Мира 1", source_type="WEB")
        docs = {URL: "Север, Мира 1 принял первых гостей в октябре 2026",
                second: "В октябре 2026 Север впервые распахнул двери на Мира 1"}
        self.assertCountEqual(probable_sources(facts, docs, TODAY, place), docs)
        facts.independent = False
        self.assertFalse(probable_sources(facts, docs, TODAY, place))

    def test_calendar_boundaries(self):
        for month in ["2026-06", "2026-12", "2026-13", None]:
            self.assertFalse(month_in_window(month, TODAY))
        self.assertTrue(month_in_window("2026-07", TODAY))
        self.assertTrue(month_in_window("2026-12", date(2026, 12, 31)))

    def test_official_month_without_invented_day_or_contact(self):
        report = investigate()(Place("1", "Север", "Мира 1"))
        self.assertTrue(report.probable and report.qualifies(TODAY))
        self.assertIsNone(report.finding.opened)
        self.assertIsNone(report.finding.business_contact)
        self.assertEqual(report.finding.opening_month, "2026-10")

    def test_media_requires_matching_map(self):
        agent = investigate(official=False)
        self.assertIsInstance(agent(Place("1", "Север", "Мира 1", source_type="WEB")), IncompleteResearch)
        self.assertTrue(agent(Place("123", "Север", "Мира 1")).probable)

    def test_announcement_and_missing_evidence(self):
        for text in ("Север, Мира 1 откроется в октябре 2026", "Север открылся в октябре 2026",
                     "Север, Мира 1 вновь открылся после ремонта в октябре 2026"):
            self.assertIsInstance(investigate(text=text)(Place("1", "Север", "Мира 1")), IncompleteResearch)


class Access(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, {"CANDIDATE_VIEWER_IDS": "123, 456"})
    async def test_private_allowlist_and_callback(self):
        self.assertTrue(can_review(123, "private"))
        self.assertFalse(can_review(123, "group"))
        self.assertFalse(can_review(999, "private"))
        self.assertNotIn("candidates_", str(main_menu()))
        call = Mock(message=Mock(spec=Message), answer=AsyncMock())
        call.message.chat = Mock(type="private")
        call.from_user.id = 999
        with patch("app.bot.handlers.menu.AsyncConnection.connect") as connect:
            await menu(call, MenuCb(action="candidates_0"))
            connect.assert_not_called()
        call.answer.assert_awaited_once()

    def test_partial_label(self):
        text = format_card({"probable": True, "place": {"name": "<X>", "address": "Мира 1"},
                            "finding": {"category": "Кафе", "opened": None, "opening_month": "2026-10"},
                            "sources": [URL]})
        self.assertIn("Частично", text)
        self.assertIn("точный день неизвестен", text)
        self.assertIn("&lt;X&gt;", text)
