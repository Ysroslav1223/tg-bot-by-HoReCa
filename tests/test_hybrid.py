import os
import unittest
from datetime import date, time
from unittest.mock import AsyncMock, Mock, patch
from zoneinfo import ZoneInfo

import httpx
import psycopg
from psycopg.types.json import Jsonb

from app.bot.delivery import format_card
from app.bot.preferences import daily
from app.discovery.domain import Category
from app.discovery.enrich import BusinessContact, contacts
from app.discovery.feed import initialize, sync_channel
from app.discovery.storage import initialize as schema
from app.scheduler import cycle


def article(number):
    return f"""<div class="tgme_widget_message" data-post="local_news/{number}">
    <div class="tgme_widget_message_text">Открылось кафе Север, Мира 2</div>
    <a class="tgme_widget_message_date"><time datetime="2026-07-12T10:00:00Z"></time></a></div>"""


def page(*numbers, cursor=None):
    html = "".join(article(n) for n in numbers)
    if cursor:
        html += f'<a data-before="{cursor}"></a>'
    return httpx.Response(200, text=html, request=httpx.Request("GET", "https://t.me"))


def payload():
    return {"place": {"name": "Север", "address": "Мира 2", "city": "Калининград"},
            "finding": {"category": "Кафе", "opened": None, "new_location": True},
            "sources": ["https://t.me/local_news/7", "https://2gis.ru/firm/1"],
            "opening_hint": "2026-07-12", "probable": True}


class Hybrid(unittest.IsolatedAsyncioTestCase):
    async def test_daily_bounds(self):
        db = AsyncMock()
        db.execute.return_value.fetchone.return_value = ("organizations",)
        db.execute.return_value.fetchall.return_value = [(1, payload(), "PROBABLE")]
        rows = await daily(db, {Category.CAFE}, date(2026, 12, 17))
        self.assertIn("Дата открытия не установлена", format_card(rows[0]))
        self.assertEqual(await daily(db, {Category.CAFE}, date(2027, 1, 13)), [])

    @patch.dict(os.environ, CONTACT_LIMIT="0")
    @patch("app.scheduler.tick", return_value="finished")
    async def test_no_paid_default(self, tick):
        with patch("app.scheduler.agent_process") as paid:
            self.assertEqual(await cycle(Mock(), time()), "finished")
            paid.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
class HybridStorage(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["TEST_DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.db.execute("CREATE SCHEMA hybrid_test")
        self.db.execute("SET LOCAL search_path TO hybrid_test")
        schema(self.db)
        initialize(self.db)

    def test_pagination_resume_and_retries(self):
        client = Mock()
        client.get.side_effect = [page(3, 4, cursor=3), page(7, 8, cursor=7),
                                  httpx.ConnectTimeout("timeout"), httpx.ConnectTimeout("timeout"),
                                  page(4, 5, 6, cursor=4), page(1, 2), page(7, 8, cursor=7)]
        def sync(n):
            sync_channel(self.db, client, "local_news", date(2026, 5, 1), n, ZoneInfo("UTC"))
        sync(1)
        sync(1)
        with self.assertRaises(httpx.ConnectTimeout):
            sync(1)
        sync(2)
        sync(3)
        self.assertEqual(self.db.execute("SELECT latest,gap,backfill FROM channel_progress").fetchone(),
                         (8, None, None))
        self.assertEqual(self.db.execute("SELECT count(*) FROM channel_posts").fetchone()[0], 8)
        self.assertEqual(client.get.call_count, 7)

    @patch("app.discovery.enrich.Provider.from_env")
    def test_independent_contacts(self, provider):
        self.db.execute("""INSERT INTO organizations(name,status,payload)
            VALUES ('Север','PROBABLE',%s)""", (Jsonb(payload()),))
        url = "https://example.org/team"
        model = provider.return_value
        model.search.return_value.return_value = {url: {"text":
            "Север, Мира 2. Директор Иван Примеров. Для сотрудничества team@example.org"}}
        model.chat.return_value.with_structured_output.return_value.invoke.return_value = BusinessContact(
            manager="Иван Примеров", role="Директор", business_contact="team@example.org", source=url)
        contacts(self.db, 1)
        contacts(self.db, 1)
        self.assertEqual(self.db.execute("SELECT status,payload->>'contact_source' FROM organizations").fetchone(),
                         ("PROBABLE", url))
        self.assertEqual(self.db.execute("SELECT count(*) FROM contacts").fetchone()[0], 1)
        model.search.return_value.assert_called_once()

    @patch("app.discovery.enrich.Provider.from_env")
    def test_contact_error_preserves_status(self, provider):
        self.db.execute("""INSERT INTO organizations(name,status,payload)
            VALUES ('Север','VERIFIED',%s)""", (Jsonb(payload()),))
        provider.return_value.search.return_value.side_effect = TimeoutError()
        contacts(self.db, 1)
        self.assertEqual(self.db.execute("SELECT status FROM organizations").fetchone()[0], "VERIFIED")
        self.assertEqual(self.db.execute("SELECT status FROM hybrid_jobs").fetchone()[0], "ERROR")

    @patch("app.discovery.enrich.Provider.from_env")
    @patch("app.discovery.enrich.candidates")
    @patch("app.discovery.enrich.extract_mentions")
    def test_paid_extraction_cached_and_bounded(self, extract, maps, provider):
        from app.discovery.enrich import resolve_posts
        from app.discovery.domain import Place
        url = "https://t.me/local_news/7"
        post = {"published": "2026-07-12T10:00:00Z", "text": "Открылось кафе Север, Мира 2"}
        card = Place("42", "Север", "Мира 2", category=Category.CAFE)
        mention = Place(url, "Север", "Мира 2", source_type="TELEGRAM", source_url=url,
                        excerpt=post["text"], published_at=post["published"])
        maps.return_value = [card]
        extract.return_value = [mention]
        args = Mock(city_id="123", city="Калининград")
        with patch.dict(os.environ, DGIS_API_KEY="test"):
            for _ in range(2):
                result = resolve_posts(self.db, args, {url: post}, [], 1, date(2026, 6, 17))
                self.assertEqual(len(result), 2)
            maps.assert_called_once_with("123", "Север", 1, date(2026, 6, 17), "test")
            maps.return_value = []
            result = resolve_posts(self.db, args, {url: post}, [], 1, date(2026, 6, 18))
            self.assertEqual(result, [mention])
            self.assertEqual(maps.call_args.args[3], date(2026, 6, 18))
        extract.assert_called_once()
