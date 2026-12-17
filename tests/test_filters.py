import asyncio
import os
import sys
import unittest
from datetime import date

from psycopg import AsyncConnection

from app.bot import preferences
from app.discovery.domain import Category
from app.discovery.research import ExtractedFinding, confirmed_sources


class Filters(unittest.TestCase):
    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
    def test_candidate_categories(self):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(self.check_candidates())

    async def check_candidates(self):
        async with await AsyncConnection.connect(os.environ["TEST_DATABASE_URL"]) as db:
            async with db.transaction(force_rollback=True):
                await db.execute("""
                    SET LOCAL search_path TO pg_temp;
                    CREATE TEMP TABLE organizations AS
                    SELECT id,name,NULL::text AS category,'Мира' AS address,'NEW' AS status,
                           false AS demo,now() AS created_at
                    FROM (VALUES (1,'Север'),(2,'Teboil, заправочная станция'),
                                 (3,'АЗС'),(4,'Спорный'),(5,'Другой')) AS v(id,name);
                    CREATE TEMP TABLE organization_sources AS
                    SELECT * FROM (VALUES (1,'Кафе'),(1,'Кафе'),(2,'Кафе'),(3,'Кафе'),
                                          (4,'Кафе'),(4,'Рестораны'),(5,'Рестораны'))
                    AS v(organization_id,category);
                """)
                rows = await preferences.candidates(db, 0, Category.CAFE)
                self.assertEqual([row[0] for row in rows], ["Север"])

    def test_requires_independent_cited_evidence_without_conflicts(self):
        urls = ["https://one.example/news", "https://two.example/news"]
        finding = ExtractedFinding(category=Category.CAFE, opening_sources=urls,
                                   independent=True, unresolved_conflict=False,
                                   opened=date.today(), new_location=True,
                                   manager=None, role=None, business_contact=None)
        self.assertEqual(confirmed_sources(finding, urls), urls)
        self.assertFalse(confirmed_sources(finding, urls[:1]))
        finding.independent = False
        self.assertFalse(confirmed_sources(finding, urls))
        finding.independent = True
        finding.unresolved_conflict = True
        self.assertFalse(confirmed_sources(finding, urls))

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
    def test_personalized_feed(self):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(self.check_feed())

    async def check_feed(self):
        async with await AsyncConnection.connect(os.environ["TEST_DATABASE_URL"]) as db:
            async with db.transaction(force_rollback=True):
                await db.execute("CREATE SCHEMA filter_test")
                await db.execute("SET LOCAL search_path TO filter_test")
                await db.execute("""CREATE TABLE organizations (
                    id text, category text, demo boolean, last_verified_at timestamptz, status text DEFAULT 'VERIFIED', payload jsonb)""")
                await db.execute("""
                    INSERT INTO organizations (id,category,demo,last_verified_at,payload)
                    SELECT category, category, false, '2026-12-16 10:00+03',
                           jsonb_build_object('finding', jsonb_build_object(
                               'opened', opened, 'category', category, 'new_location', true))
                    FROM (VALUES ('Кафе', '2026-12-16'), ('Отели', '2026-06-16'),
                                 ('Рестораны', '2026-12-10'), ('Глэмпинги', '2026-12-01'),
                                 ('Кафе', '2026-12-17'), ('Кафе', '2026-06-15'))
                         AS samples(category, opened)
                """)
                await preferences.selected(db, 1)
                await db.execute("""
                    INSERT INTO organizations (id,category,demo,last_verified_at,status,payload)
                    SELECT month, 'Кафе', false, '2026-12-16 10:00+03', 'PROBABLE',
                           jsonb_build_object('finding', jsonb_build_object('opened', NULL,
                               'opening_month', month, 'category', 'Кафе', 'new_location', true))
                    FROM (VALUES ('2026-06'), ('2026-07'), ('2026-12')) AS sample(month)
                """)
                await preferences.save(db, 1, {Category.CAFE})
                for user, count in [(1, 2), (2, 5)]:
                    choices = await preferences.selected(db, user)
                    cards = await preferences.daily(db, choices, date(2026, 12, 16))
                    self.assertEqual(len(cards), count)
                    self.assertEqual([c["finding"]["opening_month"] for c in cards if c["probable"]], ["2026-07"])
                    self.assertEqual({card["finding"]["category"] for card in cards}, choices)


class CategoryButtons(unittest.IsolatedAsyncioTestCase):
    async def test_cafe_button_overrides_saved_choices_for_one_view(self):
        from unittest.mock import AsyncMock, Mock, patch
        from aiogram.types import Message
        from app.bot import keyboards
        from app.bot.callbacks import MenuCb
        from app.bot.handlers.menu import menu

        button = next(b for row in keyboards.browse().inline_keyboard for b in row if b.text == "Кафе")
        call = Mock(message=Mock(spec=Message, edit_text=AsyncMock()), answer=AsyncMock())
        call.message.chat = Mock(type="private")
        call.message.answer = AsyncMock()
        with patch.dict(os.environ, {"DATABASE_URL": "test"}), \
                patch("app.bot.handlers.menu.AsyncConnection.connect", return_value=AsyncMock()), \
                patch("app.bot.preferences.selected", return_value=set(Category)), \
                patch("app.bot.preferences.daily", return_value=[]) as daily, \
                patch("app.bot.preferences.candidates", return_value=[("Север", "Мира 1", "NEW", 1)]) as pending:
            await menu(call, MenuCb.unpack(button.callback_data))
        self.assertEqual(daily.await_args.args[1], {Category.CAFE})
        self.assertEqual(pending.await_args.args[2], Category.CAFE)
        call.message.answer.assert_not_awaited()
        self.assertIn("Север", call.message.edit_text.await_args.args[0])

    def test_candidate_pagination_keeps_category(self):
        from app.bot.keyboards import candidate_page
        from app.bot.callbacks import MenuCb
        buttons = candidate_page(0, True, Category.RESTAURANT)
        self.assertEqual(MenuCb.unpack(buttons.inline_keyboard[0][0].callback_data).action,
                         "candidates_RESTAURANT_5")
