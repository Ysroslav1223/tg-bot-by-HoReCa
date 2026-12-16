import os
import unittest
from unittest.mock import patch

import httpx

from app.discovery.providers import Provider
from app.discovery.web_search import Budget, LimitReached


class ProviderTests(unittest.TestCase):
    @patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "AGENT_MODEL": "custom"}, clear=True)
    def test_existing_env_preserves_openai(self):
        provider = Provider.from_env()
        self.assertEqual((provider.name, provider.model), ("openai", "custom"))
        self.assertNotIn("test-key", repr(provider))

    @patch.dict(os.environ, {"OPENAI_API_KEY": "test", "AI_PROVIDER": "deepseek"}, clear=True)
    def test_no_silent_fallback(self):
        with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
            Provider.from_env()
        os.environ["AI_PROVIDER"] = "typo"
        with self.assertRaisesRegex(ValueError, "AI_PROVIDER"):
            Provider.from_env()

    @patch("app.discovery.web_search.httpx.post")
    def test_search_does_not_send_internal_data(self, post):
        post.return_value.json.return_value = {"results": [
            {"url": "https://example.org", "summary": "snippet", "content": "page"},
            {"url": "https://news.example", "summary": "report"},
            {"url": "file:///private", "content": "untrusted"},
            {"url": "https://empty.example"},
        ]}
        search = Provider("deepseek", "deepseek-flash", "test").search()
        budget = Budget(0, 1)
        docs = search(None, budget, "internal task", "internal data", query="кафе")
        self.assertEqual(docs, {"https://example.org": {"text": "page"},
                                "https://news.example": {"text": "report"}})
        self.assertEqual(post.call_args.kwargs["json"],
                         {"query": "кафе", "count": 6, "need_content": True})
        with self.assertRaises(LimitReached):
            search(None, budget, "", "", query="кафе")
        post.assert_called_once()

    @patch("app.discovery.web_search.httpx.post", side_effect=httpx.TimeoutException("secret"))
    def test_error_consumes_search_budget_without_disclosing_secret(self, post):
        budget = Budget(2, 1)
        search = Provider("deepseek", "deepseek-flash", "test").search()
        with self.assertRaisesRegex(ValueError, "^DeepSeek Search недоступен$"):
            search(None, budget, "", "", query="кафе")
        self.assertEqual((budget.calls, budget.searches), (2, 0))
