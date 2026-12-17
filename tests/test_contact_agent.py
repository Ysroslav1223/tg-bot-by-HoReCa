import os
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock, Mock

import httpx
import psycopg
from psycopg.types.json import Jsonb

from app import contact_agent
from app.discovery.feed import initialize, early
from app.discovery.public_contacts import from_guide, from_post, from_site, collect
from app.discovery.telegram import public_posts, global_posts
from app.discovery.storage import initialize as schema, save_payload
from app.discovery.web_search import usage_hook
from app.bot.delivery import format_card

PLACE = {"name":"Север, кафе", "city":"Калининград", "address":"проспект Мира, 2"}
URL = "https://t.me/news39/12"
SITE = "https://example.org/"
GUIDE = """<a href="tel:+78000000000">Инфоцентр</a><h1>Кафе «Север»</h1>
<ul class="vi-table__map"><li>Калининград, пр-т Мира, 2</li><li>Показать на карте</li></ul>
<div class="vi-table__description"><a href="tel:+74012000000"></a>
<a href="https://vk.ru/sever"></a></div>"""


class TestContacts(unittest.TestCase):
    def test_exact_branch(self):
        found = from_guide(PLACE, GUIDE, SITE)
        self.assertEqual(found["Телефон"]["value"], "+74012000000")
        self.assertEqual(found["ВКонтакте"]["source"], SITE)
        for key, value in [("city","Москва"), ("name","Юг"), ("address","проспект Мира, 21")]:
            self.assertFalse(from_guide(dict(PLACE, **{key:value}), GUIDE, SITE))

    def test_department_and_links(self):
        html = """<h1>Север</h1>Калининград проспект Мира 2
          <p>Поставщики и сотрудничество <a href="mailto:trade@example.org">почта</a></p>"""
        found = from_site(PLACE, html, SITE)
        self.assertEqual(found["Сотрудничество"]["value"], "trade@example.org")
        self.assertFalse(from_site(PLACE, html.replace("2","22"), SITE))
        post = """<div data-post="news39/12"><div class="tgme_widget_message_text">
          <a href="https://t.me/sever">Север</a><a href="https://t.me/editor">Автор</a>
          <a href="javascript:invalid">Север</a></div></div>"""
        self.assertEqual(from_post(PLACE, post, URL), {"Telegram":{"value":"https://t.me/sever","source":URL}})

    @patch.dict(os.environ, {"CONTACT_LIMIT":"0"}, clear=True)
    def test_default_no_spend(self):
        self.assertEqual(contact_agent.stage("management")["status"], "disabled")
        self.assertEqual(global_posts("Калининград", date.today()), {})

    @patch("app.discovery.enrich.contacts")
    @patch("app.discovery.providers.Provider.from_env")
    def test_measure_both_requests(self, provider, contacts):
        provider.return_value.name = "routerai"
        def simulate(db, limit, model):
            response = httpx.Response(200, json={"usage":{"total_tokens":25,"cost":0.1}})
            usage_hook.get()(response)
            provider.return_value.chat.call_args.kwargs["http_client"].event_hooks["response"][0](response)
            return {"calls":2}
        contacts.side_effect = simulate
        result = contact_agent.paid(Mock(),1)
        self.assertTrue(result["complete"])
        self.assertEqual(result["tokens"],50)
        self.assertEqual(result["cost_rub"],0.2)


class TestGlobal(unittest.IsolatedAsyncioTestCase):
    @patch.dict(os.environ, TG_API_ID="1", TG_API_HASH="test", TG_SESSION="", TG_GLOBAL_QUERIES="2")
    @patch("app.discovery.telegram.TelegramClient")
    async def test_no_paid_stars(self, klass):
        client = klass.return_value = AsyncMock(return_value=SimpleNamespace(chats=[],messages=[]))
        await public_posts("Калининград",date.today(),30,global_only=True)
        self.assertEqual(client.await_count,2)
        for call in client.await_args_list:
            self.assertIsNone(call.args[0].allow_paid_stars)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires PostgreSQL")
class Storage(unittest.TestCase):
    @patch("app.discovery.public_contacts.directory", return_value=[(SITE,"север")])
    @patch("app.discovery.public_contacts.get_page", return_value=GUIDE)
    @patch.dict(os.environ, CONTACT_SITES="")
    def test_reuse(self, page, index):
        with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            db.execute("CREATE SCHEMA contact_test")
            db.execute("SET LOCAL search_path TO contact_test")
            schema(db)
            initialize(db)
            payload = dict(place=PLACE, finding=dict(category="Кафе",opened="2026-07-12"), sources=[SITE])
            org = db.execute("INSERT INTO organizations(name,status,payload) VALUES ('Север','VERIFIED',%s) RETURNING id",
                             (Jsonb(payload),)).fetchone()[0]
            self.assertEqual(collect(db,12)["found"],1)
            self.assertEqual(collect(db,12)["checked"],0)
            save_payload(db,org,payload)
            text = format_card(db.execute("SELECT payload FROM organizations").fetchone()[0])
            self.assertIn("+74012000000",text)
            self.assertIn("ВКонтакте",text)
            self.assertTrue(early(db,URL,date.today(),"Ищем повара в новый ресторан"))
            self.assertEqual(db.execute("SELECT count(*) FROM early_openings").fetchone()[0],1)
            index.assert_called_once()
