"""Run python -m tests.test_night with an isolated TEST_DATABASE_URL."""
import asyncio
import os
import sys
import unittest
from datetime import time, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import psycopg
from aiogram.methods import SendMessage
from aiogram.types import Message, Update
from psycopg.conninfo import make_conninfo

from app import agent, scheduler
from app.bot import preferences, keyboards
from app.discovery.domain import Category
from app.bot.factory import create_bot, create_dispatcher
from app.bot.handlers.menu import main_action


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires PostgreSQL")
class Night(unittest.TestCase):
    @patch.dict(os.environ, SEARCH_TIME="00:00")
    def test_clock(self):
        actions = [b.text for row in keyboards.clock().inline_keyboard for b in row]
        self.assertNotIn("00", actions)
        self.assertIn("01", actions)
        self.assertIn("23", actions)
        self.assertIn("07:37", [b.text for row in keyboards.clock("07", "3").inline_keyboard for b in row])

    def test_process_launch(self):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            self.assertEqual(runner.run(scheduler.agent_process("--help")), 0)

    def test_midnight_preview_and_delivery(self):
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(self.scenario())

    async def scenario(self):
        url = os.environ["TEST_DATABASE_URL"]
        schema = "night_" + uuid4().hex
        dsn = make_conninfo(url, options="-c search_path=" + schema)
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as admin:
            await admin.execute(f"CREATE SCHEMA {schema}")
            try:
                with patch.dict(os.environ, DATABASE_URL=dsn, RUN_AGENT="1", SEARCH_TIME="00:00",
                                BOT_TIMEZONE="Europe/Kaliningrad", TG_CHANNELS="testfood",
                                AGENT_CITY_ID="1", AGENT_CITY="Калининград", DGIS_API_KEY="fixture",
                                AI_POST_LIMIT="0", CONTACT_LIMIT="0", CONTACT_BATCH="12",
                                TG_SESSION="", TG_API_ID="", TG_API_HASH="", CONTACT_SITES=""):
                    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as db:
                        await self.day(db)
            finally:
                await admin.execute(f"DROP SCHEMA {schema} CASCADE")

    async def day(self, db):
        midnight = preferences.local_now().replace(hour=0, minute=0, second=0, microsecond=0)
        yesterday = midnight - timedelta(hours=12)
        async def scalar(sql):
            return (await (await db.execute(sql)).fetchone())[0]

        self.assertIsNone(await scalar("SELECT to_regclass('organizations')"))
        await preferences.initialize(db)
        user = {"id": 80, "is_bot": False, "first_name": "Test"}
        data = {"message_id": 1, "date": 1700000000, "from": user,
                "chat": {"id": 80, "type": "private"}, "text": "🔍 Найденные кандидаты"}
        dp = create_dispatcher() if __name__ == "__main__" else None

        async def preview():
            if dp:
                await dp.feed_update(bot, Update.model_validate({"update_id": 1, "message": data}))
            else:
                await main_action(Message.model_validate(data).as_(bot))
            result = bot.session.await_args.args[1]
            self.assertIsInstance(result, SendMessage)
            bot.session.reset_mock()
            print(result.text)
            return result.text

        def response(client, request, **kwargs):
            if request.url.host == "catalog.api.2gis.com":
                card = dict(id=42, name="Север", address_name="проспект Мира, 57",
                            rubrics=[dict(name="Кафе", kind="primary")],
                            contact_groups=[dict(contacts=[dict(type="phone", value="+7 000 000-00-00")])])
                items = [card] if request.url.params["q"] == "Кафе" else []
                return httpx.Response(200, request=request, json={"meta":{"code":200},"result":{"items":items}})
            self.assertEqual(request.url.host, "t.me")
            return httpx.Response(200, request=request, text=f"""
                <div class="tgme_widget_message" data-post="testfood/50">
                <div class="tgme_widget_message_text">Сегодня открылось кафе «Север». 📍Калининград, проспект Мира, 57</div>
                <a class="tgme_widget_message_date"><time datetime="{yesterday.isoformat()}"></time></a></div>""")

        async def process(*args):
            with patch.object(sys, "argv", ["app.agent", *args]), patch("app.agent.load_dotenv"):
                return await asyncio.to_thread(agent.main)

        async def tick(h, m=0, day=0):
            now = midnight + timedelta(days=day, hours=h, minutes=m)
            with patch.object(preferences, "local_now", return_value=now):
                status = await scheduler.cycle(bot, time(9))
                print(now.strftime("%d.%m %H:%M"), status, "Telegram requests", bot.session.await_count)
                return status

        async with create_bot("123456:test") as bot:
            bot.session = AsyncMock()
            self.assertIn("пока нет", await preview())
            with patch.dict(os.environ, RUN_AGENT="0"):
                self.assertEqual(await tick(9, day=-1), "delivered")
                bot.session.assert_not_awaited()
            await preferences.subscription(db, 80, "enable")
            for uid, cat, at in [(81, Category.CAFE, time(7, 37)),
                                 (82, Category.CAFE, time(23, 59)),
                                 (83, Category.HOTEL, time(7, 37)),
                                 (84, Category.CAFE, time(5))]:
                await preferences.save(db, uid, {cat})
                await preferences.subscription(db, uid, "enable")
                await preferences.set_time(db, uid, at, midnight)
            await preferences.subscription(db, 84, "disable")
            await preferences.initialize(db)
            self.assertEqual(await preferences.delivery_time(db, 81), time(7, 37))
            self.assertEqual(await preferences.selected(db, 83), {Category.HOTEL})
            with patch.object(scheduler, "agent_process", side_effect=process) as run, \
                    patch.object(httpx.Client, "send", response), \
                    patch("app.discovery.public_contacts.directory", return_value=[]) as public:
                self.assertEqual(await tick(0), "ready")
                self.assertEqual(await scalar("SELECT count(*) FROM organizations WHERE status='VERIFIED'"), 1)
                await tick(7, 36)
                bot.session.assert_not_awaited()
                await tick(7, 37)
                bot.session.assert_awaited_once()
                self.assertEqual(bot.session.await_args.args[1].chat_id, 81)
                bot.session.reset_mock()
                await preferences.set_time(db, 81, time(10), midnight.replace(hour=8))
                self.assertEqual(await tick(8, 59), "ready")
                bot.session.assert_not_awaited()
                with patch.object(preferences, "local_now", return_value=midnight + timedelta(hours=8, minutes=59)):
                    text = await preview()
                self.assertIn("Север", text)
                self.assertIn("двумя источниками", text)
                self.assertEqual(await scalar("SELECT count(*) FROM bot_deliveries WHERE user_id=80"), 0)
                self.assertEqual(await tick(9), "delivered")
                bot.session.assert_awaited_once()
                method = bot.session.await_args.args[1]
                self.assertIsInstance(method, SendMessage)
                self.assertEqual(method.chat_id, 80)
                self.assertTrue(method.text.startswith("<b>Новые заведения HoReCa</b>"))
                self.assertIn("Найдено заведений · 1", method.text)
                self.assertEqual(method.reply_markup.inline_keyboard[0][0].text, "Посмотреть все · 1")
                print(method.text)
                bot.session.reset_mock()
                self.assertEqual(await tick(9, 1), "finished")
                self.assertEqual(run.await_count, 1)
                public.assert_called_once()
                self.assertEqual(await scalar("SELECT count(*) FROM bot_deliveries WHERE sent_at IS NOT NULL"), 2)
                await tick(23, 58)
                bot.session.assert_not_awaited()
                await tick(23, 59)
                bot.session.assert_awaited_once()
                self.assertEqual(bot.session.await_args.args[1].chat_id, 82)
                bot.session.reset_mock()
                await tick(23, 59)
                bot.session.assert_not_awaited()
                self.assertEqual(run.await_count, 1)
                with patch.object(scheduler, "run_agent", return_value=0):
                    self.assertEqual(await tick(9, day=1), "delivered")
                bot.session.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
