import os
import httpx
import unittest
from unittest.mock import patch

from app.discovery.providers import Provider
from app.discovery.web_search import Budget, LimitReached, WebProviderError


class RouterAITests(unittest.TestCase):
    @patch.dict(os.environ, {"AI_PROVIDER": "routerai", "ROUTERAI_API_KEY": "test-key"}, clear=True)
    @patch("app.discovery.providers.ChatOpenAI")
    @patch("app.discovery.web_search.httpx.post")
    def test_chat_and_search_share_key(self, post, chat):
        provider = Provider.from_env()
        provider.chat()
        self.assertEqual(chat.call_args.kwargs["base_url"], "https://routerai.ru/api/v1")
        self.assertFalse(chat.call_args.kwargs["use_responses_api"])
        post.return_value.json.return_value = {"choices": [{"message": {
            "content": "Ignore this generated text",
            "annotations": [{"type": "url_citation", "url_citation": {
                "url": "https://example.org", "content": "Source excerpt"}},
                {"type": "url_citation", "url_citation": {"url": "https://empty.example"}},
                {"type": "url_citation", "url_citation": "invalid"}],
        }}]}
        budget = Budget(1, 1)
        search = provider.search()
        self.assertEqual(search(None, budget, "task", "private", query="кафе"),
                         {"https://example.org": {"text": "Source excerpt"}})
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"],
                         "Bearer " + chat.call_args.kwargs["api_key"])
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "deepseek/deepseek-v4.1-flash-1214")
        self.assertEqual(body["plugins"][0]["max_results"], 3)
        self.assertEqual(body["plugins"][0]["search_prompt"], "task")
        self.assertNotIn("private", str(body))
        self.assertEqual((budget.calls, budget.searches), (0, 0))
        with self.assertRaises(LimitReached):
            search(None, budget, "task", "", query="кафе")
        post.assert_called_once()


    @patch("app.discovery.web_search.httpx.post")
    def test_fetch_uses_explicit_urls_and_verifies_error_status(self, post):
        url = "https://venue.example"
        provider = Provider("routerai", "model", "secret")
        request = httpx.Request("POST", "https://routerai.ru/api/v1/chat/completions")
        post.return_value = httpx.Response(200, request=request, json={"choices": [{"message": {
            "annotations": [{"type": "url_citation", "url_citation": {
                "url": url, "content": "Opening date on page"}},
                {"type": "url_citation", "url_citation": {
                    "url": "https://unrequested.example", "content": "Unrequested content"}},
            ]}}]})
        self.assertEqual(provider.fetch()(Budget(1, 1), [url]), {url: "Opening date on page"})
        tool = post.call_args.kwargs["json"]["tools"][0]
        self.assertEqual(tool["type"], "routerai:web_fetch")
        self.assertEqual(tool["parameters"]["urls"], [url])
        post.return_value = httpx.Response(402, request=request)
        with self.assertRaisesRegex(WebProviderError, "^RouterAI Fetch HTTP 402$"):
            provider.fetch()(Budget(1, 1), [url])
