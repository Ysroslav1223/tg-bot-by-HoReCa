import asyncio
import os
import sys
import unittest
from datetime import time, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import psycopg
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import SendMessage
from aiogram.types import Message, Update
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from app import scheduler
from app.bot import delivery, preferences
from app.bot.callbacks import MenuCb
from app.bot.handlers.menu import menu
from app.bot.factory import create_bot, create_dispatcher
from app.discovery.domain import Category


def sample(day):
    return {"place": {"name": "<Лето>", "address": "Мира 1"},
            "finding": {"category": "Кафе", "opened": day.isoformat(), "new_location": True},
            "sources": ["javascript:bad", "https://example.org/a?x=1&y=2"]}


class Interaction(unittest.IsolatedAsyncioTestCase):
    async def test_category_paging_edits_one_message(self):
        message = Mock(spec=Message, chat=Mock(type="private"), answer=AsyncMock(), edit_text=AsyncMock())
        call = Mock(message=message, answer=AsyncMock())
        cards = [sample(preferences.local_now().date()) for _ in range(3)]
        for index, card in enumerate(cards):
            card["place"]["name"] = f"Кафе {index}"

        async def open_page(action, index):
            await menu(call, MenuCb(action=action))
            args = message.edit_text.await_args
            self.assertIn(f"Кафе {index}", args.args[0])
            rows = args.kwargs["reply_markup"].inline_keyboard
            self.assertIn(f"{index+1} / 3", [b.text for b in rows[0]])
            return {b.text: MenuCb.unpack(b.callback_data).action for row in rows for b in row}

        with patch.dict(os.environ, DATABASE_URL="test"), patch.object(
                psycopg.AsyncConnection, "connect", AsyncMock(return_value=AsyncMock())), patch.object(
                preferences, "daily", AsyncMock(return_value=cards)), patch.object(
                preferences, "candidates", AsyncMock(return_value=[])):
            first = await open_page("show_CAFE", 0)
            self.assertNotIn("← Назад", first)
            middle = await open_page(first["Далее →"], 1)
            last = await open_page(middle["Далее →"], 2)
            self.assertNotIn("Далее →", last)
            await open_page(last["← Назад"], 1)
            cards.clear()
            await menu(call, MenuCb(action="show_CAFE"))
            self.assertIn("пока нет", message.edit_text.await_args.args[0])
            message.answer.assert_not_awaited()

    def test_digest_without_emoji(self):
        from app.bot import digest
        day = preferences.local_now().date()
        cards = []
        for category in Category:
            report = sample(day)
            report["finding"]["category"] = category.value
            report["place"]["phone"] = "123"
            report["probable"] = category == Category.CAFE
            cards.append(digest.entry(report))
        for key in (0, 42):
            for mode in ("summary", "all", "contacts"):
                for index in range(len(cards)):
                    text, markup = digest.view(key, day, cards, mode, index)
                    labels = " ".join(b.text for row in markup.inline_keyboard for b in row)
                    self.assertNotRegex(text + labels, "[🧪🔔🍽☕🏨🏕🟢🟡📞]")
                    if mode == "summary":
                        self.assertIn("Рестораны · 1", text)
                    else:
                        self.assertIn("подтверждено", text.lower())

    def test_card(self):
        text = delivery.format_card(sample(preferences.local_now().date()))
        self.assertIn("&lt;Лето&gt;", text)
        self.assertIn('href="https://example.org/a?x=1&amp;y=2"', text)
        self.assertNotIn("javascript", text)

    async def test_unavailable(self):
        call = Mock(message=Mock(spec=Message), answer=AsyncMock())
        call.message.answer = AsyncMock()
        with patch.dict(os.environ, DATABASE_URL="test"), patch.object(
                psycopg.AsyncConnection, "connect", AsyncMock(side_effect=psycopg.OperationalError)):
            await menu(call, MenuCb(action="today"))
        self.assertIn("недоступна", call.message.answer.await_args.args[0])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
class Integration(unittest.TestCase):
    def test_restart_and_race(self):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(self.scenario())

    async def scenario(self):
        schema = "bot_test_" + uuid4().hex
        url = os.environ["TEST_DATABASE_URL"]
        dsn = make_conninfo(url, options="-c search_path=" + schema)
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as admin:
            await admin.execute(f"CREATE SCHEMA {schema}")
            try:
                with patch.dict(os.environ, DATABASE_URL=dsn, RUN_AGENT="1"):
                    await self.check_delivery(dsn)
                    await self.check_digest(dsn)
                    await self.check_dispatcher()
            finally:
                await admin.execute(f"DROP SCHEMA {schema} CASCADE")

    async def check_delivery(self, dsn):
        now = preferences.local_now()
        report = sample(now.date())
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as db:
            await preferences.initialize(db)
            await db.execute(Path("app/discovery/schema.sql").read_text(encoding="utf-8"))
            for demo, status in [(True, "VERIFIED"), (False, "CONFLICT"), (False, "VERIFIED")]:
                await db.execute("""
                    INSERT INTO organizations(name, category, demo, status, last_verified_at, payload)
                    VALUES ('Лето','Кафе',%s,%s,%s,%s)
                """, (demo, status, now, Jsonb(report)))
            for uid, cat in [(1, Category.CAFE), (2, Category.HOTEL), (3, Category.CAFE)]:
                await preferences.save(db, uid, {cat})
                await preferences.subscription(db, uid, "enable")
            await preferences.subscription(db, 3, "disable")
        call = Mock(message=Mock(spec=Message), answer=AsyncMock())
        call.message.edit_text = AsyncMock()
        call.from_user.id = 5
        for action in ["settings", "CAFE", "enable", "disable"]:
            await menu(call, MenuCb(action=action))
        async with await psycopg.AsyncConnection.connect(dsn) as db:
            self.assertEqual(await preferences.selected(db, 5), set(Category) - {Category.CAFE})
            self.assertIsNone(await preferences.subscription(db, 5))
        bot = AsyncMock()
        with patch.object(scheduler, "run_agent", side_effect=[1, 0, 0]) as agent:
            await scheduler.tick(bot, now, time())
            bot.send_message.assert_not_awaited()
            await scheduler.tick(bot, now, time())
            await scheduler.tick(bot, now, time())
            self.assertEqual(agent.await_count, 2)
            await scheduler.tick(bot, now + timedelta(days=1), time())
        bot.send_message.assert_awaited_once()
        self.assertEqual(bot.send_message.await_args.args[0], 1)
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as db:
            await preferences.initialize(db)
            self.assertIn("Лето", await delivery.history(db, 1))
            await db.execute("""UPDATE organizations SET payload=jsonb_set(payload,'{public_contacts}',%s)
                                WHERE NOT demo AND status='VERIFIED'""",
                             (Jsonb({"Почта":{"value":"info@example.org","source":"https://example.org"}}),))
            self.assertIn("info@example.org", await delivery.history(db, 1))
            self.assertNotIn("info@example.org", await delivery.history(db, 4))
            self.assertFalse(await preferences.daily(db, set(Category), now.date(), 1))
            reports = await preferences.daily(db, set(Category), now.date(), 3)
            self.assertEqual(len(reports), 1)
            send = AsyncMock()
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other:
                await asyncio.gather(*(delivery.deliver(conn, 3, reports, send) for conn in (db, other)))
            send.assert_awaited_once()
            with self.assertRaises(TimeoutError):
                await delivery.deliver(db, 4, reports, AsyncMock(side_effect=TimeoutError))
            self.assertEqual(await delivery.deliver(db, 4, reports, send), 0)
            self.assertIn("пуст", await delivery.history(db, 4))

            method = SendMessage(chat_id=6, text="Проверка")
            limited = TelegramRetryAfter(method=method, message="Rate limited", retry_after=1)
            with self.assertRaises(TelegramRetryAfter):
                await delivery.deliver(db, 6, reports, AsyncMock(side_effect=limited))
            self.assertEqual(await delivery.deliver(db, 6, reports, AsyncMock()), 1)
            await preferences.save(db, 7, {Category.CAFE})
            await preferences.subscription(db, 7, "enable")
            blocked = TelegramForbiddenError(method=method, message="Blocked")
            with self.assertRaises(TelegramForbiddenError):
                await delivery.deliver(db, 7, reports, AsyncMock(side_effect=blocked), automatic=True)
            self.assertIsNone(await preferences.subscription(db, 7))

    async def check_digest(self, dsn):
        from app.bot import digest
        from app.bot.handlers.menu import open_section
        today = preferences.local_now().date()
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as db:
            await preferences.save(db, 81, {Category.CAFE})
            await preferences.subscription(db, 81, "enable")
            batch = [(uuid4(), sample(today)) for _ in range(8)]
            for i, (_, card) in enumerate(batch):
                card["place"]["name"] = f"Кафе {i}"
                card["probable"] = i != 0
                if i < 5:
                    card["place"]["phone"] = "123"
            send = AsyncMock()
            self.assertEqual(await delivery.deliver(db, 81, batch, send, automatic=True), 1)
            self.assertEqual(await delivery.deliver(db, 81, batch, send, automatic=True), 0)
            send.assert_awaited_once()
            summary = send.await_args.args[0]
            self.assertIn("Кафе · 8", summary)
            self.assertIn("С контактами · 5", summary)
            self.assertIn("Требуют уточнения · 7", summary)
            buttons = send.await_args.kwargs["reply_markup"].inline_keyboard
            msg = Mock(edit_text=AsyncMock(), answer=AsyncMock())

            async def click(button):
                self.assertLessEqual(len(button.callback_data.encode()), 64)
                action = MenuCb.unpack(button.callback_data).action
                await open_section(msg, 81, action, edit=True)
                args = msg.edit_text.await_args
                return args.args[0], args.kwargs["reply_markup"].inline_keyboard

            text, rows = await click(buttons[0][0])
            self.assertIn("1 из 8", text)
            text, rows = await click(rows[0][0])
            self.assertIn("Кафе 1", text)
            text, rows = await click(rows[-1][0])
            self.assertEqual(summary, text)
            text, rows = await click(buttons[1][0])
            self.assertIn("1 из 5", text)
            msg.answer.assert_not_awaited()
            key = int(MenuCb.unpack(buttons[0][0].callback_data).action.split("_")[1])
            self.assertEqual(await digest.load(db, 82, key), (None, []))
            self.assertIn("заведений · 8", await delivery.history(db, 81, True))
            await preferences.save(db, 82, {Category.CAFE})
            await preferences.subscription(db, 82, "enable")
            error = TelegramRetryAfter(method=SendMessage(chat_id=82, text="x"), message="limit", retry_after=1)
            with self.assertRaises(TelegramRetryAfter):
                await delivery.deliver(db, 82, batch, AsyncMock(side_effect=error), automatic=True)
            self.assertEqual(await delivery.deliver(db, 82, batch, AsyncMock(), automatic=True), 1)

    async def check_dispatcher(self):
        # Exercise Aiogram routing, filters and bound Message methods without Telegram I/O.
        dispatcher = create_dispatcher()
        user = {"id": 80, "is_bot": False, "first_name": "Test"}
        message = {"message_id": 1, "date": 1700000000, "from": user,
                   "chat": {"id": 80, "type": "private"}}
        async with create_bot("123456:test") as bot:
            bot.session = AsyncMock()
            await dispatcher.feed_update(bot, Update.model_validate({
                "update_id": 1, "message": {**message, "text": "/start"}
            }))
            start = bot.session.await_args.args[1]
            self.assertIsInstance(start, SendMessage)
            self.assertTrue(start.text.startswith("<b>HoReCa Scout · Калининград</b>"))
            self.assertTrue(start.reply_markup.is_persistent)
            labels = [button.text for row in start.reply_markup.keyboard for button in row]
            self.assertEqual(labels, ["🔎 По категориям", "⚙️ Мои категории",
                                      "🔔 Рассылка", "🔍 Найденные кандидаты"])
            await dispatcher.feed_update(bot, Update.model_validate({
                "update_id": 5, "message": {**message, "text": "/test_notification"}
            }))
            test = bot.session.await_args.args[1]
            self.assertEqual(test.chat_id, 80)
            self.assertIn("Тестовая подборка", test.text)
            self.assertIn("Новые заведения", test.text)
            for label, expected in zip(labels, ["Выберите категорию", "Выберите категории",
                                                "Ежедневная рассылка", "Кандидаты"]):
                await dispatcher.feed_update(bot, Update.model_validate({
                    "update_id": 3, "message": {**message, "text": label}
                }))
                section = bot.session.await_args.args[1]
                self.assertIsInstance(section, SendMessage)
                self.assertIn(expected, section.text)
                self.assertTrue(section.reply_markup.inline_keyboard)

            async def click(action):
                callback = {"id": "q", "from": user, "chat_instance": "chat",
                            "message": message, "data": MenuCb(action=action).pack()}
                await dispatcher.feed_update(bot, Update.model_validate({
                    "update_id": 2, "callback_query": callback
                }))
                return bot.session.await_args.args[1]

            self.assertEqual((await click("home")).reply_markup, start.reply_markup)
            with patch.dict(os.environ, SEARCH_TIME="00:00"):
                self.assertIn("Выберите час", (await click("clock")).text)
                self.assertIn("07", (await click("hour_07")).text)
                self.assertIn("точное время", (await click("min_073")).text)
                self.assertIn("07:37", (await click("at_0737")).text)
                self.assertIn("07:37", (await click("broadcast")).text)
                self.assertIn("занято", (await click("at_0030")).text)
                self.assertIn("07:37", (await click("broadcast")).text)
            await click("find")
            card = await click("show_CAFE")
            self.assertIn("&lt;Лето&gt;", card.text)
            self.assertIn("https://example.org", card.text)
            self.assertEqual((await click("show_CAFE")).text, card.text)
            self.assertEqual((await click("today")).text, card.text)
            self.assertIn("пуст", (await click("archive")).text)
            async with await psycopg.AsyncConnection.connect(os.environ["DATABASE_URL"], autocommit=True) as db:
                today = preferences.local_now().date()
                await preferences.subscription(db, 80, "enable")
                reports = await preferences.daily(db, {Category.CAFE}, today, 80)
                self.assertEqual(len(reports), 1)
                self.assertEqual(await delivery.deliver(db, 80, reports, AsyncMock(), automatic=True), 1)
                self.assertFalse(await preferences.daily(db, {Category.CAFE}, today, 80))
                await db.execute("UPDATE organizations SET last_verified_at=last_verified_at - interval '1 day'")
            self.assertEqual((await click("show_CAFE")).text, card.text)
            self.assertIn("заведений · 1", (await click("stats")).text)
