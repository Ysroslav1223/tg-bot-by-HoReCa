import os
import unittest
from datetime import date
from unittest.mock import Mock, patch

import httpx

from app.discovery.collect import Mention, Mentions, discovery_tools
from app.discovery.domain import Category
from app.discovery.telegram_public import channels, possible_opening, read_channels
from app.discovery.web_search import Budget


def message(number, text, stamp="2026-07-14T22:30:00+00:00", channel="city_news"):
    return f"""
    <div class="tgme_widget_message js-widget_message" data-post="{channel}/{number}">
      <div class="tgme_widget_message_text">{text}</div>
      <a class="tgme_widget_message_date"><time datetime="{stamp}"></time></a>
    </div>"""


SINCE = date(2026, 7, 15)
BODY = "В Калининграде открылось <b>кафе «Волна»</b><br>Мира, 10"
URL = "https://t.me/city_news/20"


@patch.dict(os.environ, {"BOT_TIMEZONE": "Europe/Kaliningrad"}, clear=True)
class PublicChannels(unittest.TestCase):
    def test_public_names_only(self):
        self.assertEqual(channels("@City_News,https://t.me/s/city_news/, t.me/other_channel"),
                         ["city_news", "other_channel"])
        for bad in ["https://not-t.me/channel", "t.me/+invite", "t.me/abcde/1", "@name?after=1"]:
            with self.assertRaises(ValueError):
                channels(bad)

    def test_filters(self):
        for text in ["Открылся глэмпинг у озера", "Новая кофейня на площади",
                     "Ресторан начал работу", "Отель принял первых гостей"]:
            self.assertTrue(possible_opening(text), text)
        for text in ["Открытие года — ресторан Север", "В отеле новое меню",
                     "Кафе под открытым небом", "Планируют открыть отель", "Открылся кинотеатр"]:
            self.assertFalse(possible_opening(text), text)

    def test_pagination_local_day_duplicates_and_isolation(self):
        def respond(request):
            if request.url.path == "/s/unavailable":
                return httpx.Response(429)
            self.assertEqual(request.url.host, "t.me")
            if not request.url.params:
                html = (message(20, BODY) + message(19, BODY, "bad") +
                        message(18, BODY, channel="foreign") + '<a data-before="18"></a>')
            else:
                self.assertEqual(request.url.params["before"], "18")
                html = (message(20, BODY) + message(17, BODY, "2026-07-14T21:59:00Z") +
                        message(16, "Выставка") + '<a data-before="18"></a>')
            return httpx.Response(200, text=html)

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with self.assertLogs("app.discovery.telegram_public", level="WARNING"):
                posts = read_channels(client, ["unavailable", "city_news"], SINCE, 5)
        self.assertEqual(list(posts), [URL])
        self.assertEqual(posts[URL]["text"], "В Калининграде открылось кафе «Волна» Мира, 10")
        self.assertEqual(posts[URL]["published"], "2026-07-14T22:30:00+00:00")

    def test_timeout_retry(self):
        client = Mock()
        client.get.side_effect = [
            httpx.ConnectTimeout("timeout"),
            httpx.Response(200, text=message(20, BODY), request=httpx.Request("GET", URL)),
        ]
        with self.assertLogs("app.discovery.telegram_public", level="WARNING"):
            self.assertIn(URL, read_channels(client, ["city_news"], SINCE, 1))
        self.assertEqual(client.get.call_count, 2)

    def test_inaccessible_channel_is_not_empty_success(self):
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="login"))) as client:
            with self.assertLogs("app.discovery.telegram_public"), self.assertRaises(RuntimeError):
                read_channels(client, ["no_preview"], SINCE, 1)

    def test_real_tool_from_html_to_agent_without_session(self):
        os.environ["TG_CHANNELS"] = "@city_news"
        model = Mock()
        model.with_structured_output.return_value.invoke.return_value = Mentions(venues=[
            Mention(name="Волна", excerpt="кафе «Волна»", address="Мира, 10",
                    phone="invented", url=URL, category=Category.CAFE)])
        tool = discovery_tools(model, "1", "Калининград", 1, SINCE, Budget())[1]
        response = httpx.Response(200, text=message(20, BODY), request=httpx.Request("GET", URL))
        with patch.object(httpx.Client, "get", return_value=response) as get:
            places = tool.invoke({"query": "открытие кафе"})
            self.assertEqual(tool.invoke({"query": "открытие отелей"}), [])
            get.assert_called_once()
        self.assertEqual(len(places), 1)
        place = places[0]
        self.assertEqual((place.name, place.source_type, place.source_url), ("Волна", "TELEGRAM", URL))
        self.assertTrue(place.published_at)
        self.assertEqual(place.phone, "")
