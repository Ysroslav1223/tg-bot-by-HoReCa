import json
import os
import unittest
from datetime import date
from unittest.mock import Mock, patch

import httpx
from langchain_core.messages import AIMessage
from app.discovery.providers import Provider

from app.discovery.collect import Mention, Mentions, collect, discovery_tools, extract_mentions
from app.discovery.domain import Place
from app.discovery.research import ReconciledFinding, build_graph, verify
from app.discovery.web_search import Budget, LimitReached, cited_documents


TODAY = date(2026, 12, 16)
FIRST = "https://t.me/venue/9"
SECOND = "https://press.example/news"
CONTACT = "https://venue.example/team"
POST = "Кафе Север открылось 2026-12-01, Мира 1"
ARTICLE = "Север, Мира 1, начал работу 2026-12-01"
TEAM = "Север, директор Пётр Тестов, для сотрудничества info@example.org"


def finding(**updates):
    values = dict(opening_month=None, confirmed_city=None, opening_quote=None,
            operating_quote=None, reason=None, category="Кафе", independent=True, unresolved_conflict=False,
                  opened="2026-12-01", opening_sources=[FIRST, SECOND], new_location=True,
                  manager="Пётр Тестов", role="директор", business_contact="info@example.org",
                  contact_source=CONTACT, official_opening_source=None, operating_source=None, confirmed_name="Север", confirmed_address="Мира 1",
                  confirmed_phone="00000")
    return ReconciledFinding(**{**values, **updates})


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.docs = {FIRST: POST, SECOND: ARTICLE, CONTACT: TEAM}

    def test_contact_needs_separate_attribution(self):
        facts = finding()
        self.assertCountEqual(verify(facts, self.docs, TODAY), [FIRST, SECOND, CONTACT])
        self.assertIsNone(facts.confirmed_phone)
        self.assertEqual(facts.business_contact, "info@example.org")
        for overrides in (dict(contact_source=FIRST), dict(manager="Другой"),
                          dict(business_contact="false@example.org"), dict(role="владелец")):
            facts = finding(**overrides)
            self.assertCountEqual(verify(facts, self.docs, TODAY), [FIRST, SECOND])
            self.assertIsNone(facts.business_contact)
            self.assertIsNone(facts.manager)

    def test_wrong_branch_announcement_reprint_conflict_and_invented_sources(self):
        for text in [POST, ARTICLE.replace("Мира 1", "Мира 10"),
                     ARTICLE.replace("начал работу", "откроется"),
                     ARTICLE.replace("01", "03"), "2026-12-01 Север Мира 1"]:
            self.assertFalse(verify(finding(), {FIRST: POST, SECOND: text}, TODAY))
        for overrides in [dict(unresolved_conflict=True), dict(independent=False),
                          dict(opening_sources=[FIRST, "https://invented.example/"]),
                          dict(new_location=False), dict(opened=None), dict(category=None)]:
            self.assertFalse(verify(finding(**overrides), self.docs, TODAY))

    def test_extra_conflicting_date_overrides_model_confidence(self):
        self.docs["https://other.example"] = ARTICLE.replace("12-01", "12-05")
        self.assertFalse(verify(finding(), self.docs, TODAY))

    def test_private_or_generic_contact_is_suppressed(self):
        for label in ["личный телефон", "телефон бронирования", ""]:
            facts = finding()
            self.docs[CONTACT] = TEAM.replace("для сотрудничества", label)
            self.assertTrue(verify(facts, self.docs, TODAY))
            self.assertIsNone(facts.business_contact)

    def test_official_date_and_independent_operation(self):
        facts = finding(official_opening_source=FIRST, operating_source=SECOND,
                        opening_sources=[FIRST])
        docs = {FIRST: POST, SECOND: "Север, Мира 1, работает ежедневно."}
        self.assertCountEqual(verify(facts, docs, TODAY), [FIRST, SECOND])
        self.assertFalse(verify(facts, {**docs, SECOND: docs[SECOND].replace("Мира 1", "Мира 10")}, TODAY))
        self.assertFalse(verify(facts.model_copy(update={"independent": False}), docs, TODAY))

    def test_official_date_must_be_on_fetched_page(self):
        facts = finding(official_opening_source=FIRST, operating_source=SECOND,
                        opening_sources=[FIRST])
        docs = {FIRST: POST, SECOND: "Север, Мира 1, работает ежедневно."}
        self.assertFalse(verify(facts, docs, TODAY, pages={}))
        self.assertFalse(verify(facts, docs, TODAY, pages={FIRST: "Север, Мира 1"}))
        pages = {FIRST: "# Север\nМира 1\n### Открытие ресторана 1 декабря 2026"}
        self.assertCountEqual(verify(facts, docs, TODAY, pages=pages), [FIRST, SECOND])

    def test_date_window(self):
        for day, expected in [("2026-06-15", False), ("2026-06-16", True),
                              ("2026-12-16", True), ("2026-12-17", False)]:
            docs = {k: v.replace("2026-12-01", day) for k, v in self.docs.items()}
            self.assertEqual(bool(verify(finding(opened=day), docs, TODAY)), expected)

    def test_unannotated_links_are_not_evidence(self):
        self.assertFalse(cited_documents(AIMessage(content=ARTICLE + SECOND)))

    def test_publication_requires_actual_quote_and_url(self):
        model = Mock()
        item = Mention(name="Север", address="Мира 1", url=FIRST, phone="123",
                       excerpt=POST, category="Кафе")
        model.with_structured_output.return_value.invoke.return_value = Mentions(venues=[
            item, item.model_copy(update={"url": SECOND}), item.model_copy(update={"excerpt": "fake"})])
        result = extract_mentions(model, "Город", "TELEGRAM", {FIRST: {"text": POST}}, Budget())
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].phone, "")

    def test_planner_cannot_repeat_an_executed_tool(self):
        maps, web = Mock(), Mock()
        maps.name, web.name = "search_maps", "search_web"
        maps.invoke.return_value = [Place("1")]
        model = Mock()
        model.bind_tools.return_value.invoke.return_value = AIMessage(
            content="", tool_calls=[dict(name=maps.name, id="call", args={"query": "кафе"})])
        result = collect(model, [maps, web], "кафе", Budget(2, 1))
        maps.invoke.assert_called_once()
        web.invoke.assert_not_called()
        self.assertEqual(result["failures"], [web.name])
        self.assertEqual(result["venues"], [Place("1")])

    def test_budget_counts_failed_calls_and_limits_web(self):
        model = Mock()
        model.invoke.side_effect = TimeoutError
        budget = Budget(2, 1)
        with self.assertRaises(TimeoutError):
            budget.invoke(model, [], web=True)
        with self.assertRaises(LimitReached):
            budget.invoke(model, [], web=True)
        with self.assertRaises(TimeoutError):
            budget.invoke(model, [])
        with self.assertRaises(LimitReached):
            budget.invoke(model, [])
        self.assertEqual(model.invoke.call_count, 2)


class ResponsesIntegration(unittest.TestCase):
    @patch.dict(os.environ, {"AI_PROVIDER": "openai", "OPENAI_API_KEY": "openai-key"}, clear=True)
    def test_openai(self):
        self.exercise(Provider.from_env(), "https://api.openai.com/v1/responses", 9)

    @patch.dict(os.environ, {"AI_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": "deepseek-key",
                            "AGENT_MODEL": "gpt-4.1-mini"}, clear=True)
    def test_deepseek(self):
        self.exercise(Provider.from_env(), "https://api.deepseek.com/responses", 6)

    @patch.dict(os.environ, DGIS_API_KEY="offline")
    @patch("app.discovery.collect.collect_posts", return_value={FIRST: {"text": POST}})
    @patch("app.discovery.collect.candidates", return_value=[Place("id", "Север", "Мира 1")])
    def exercise(self, provider, endpoint, calls, maps, posts):
        # Exercise the actual SDK, parser and LangGraph without network or credentials.
        requests = []
        answers = iter([(SECOND, ARTICLE), (SECOND, ARTICLE), (CONTACT, TEAM)])

        def search_response(url, *, headers, json, timeout):
            self.assertEqual(url, "https://api.deepseek.com/v1/tools/search")
            self.assertEqual(headers["Authorization"], "Bearer deepseek-key")
            self.assertIn("Город", json["query"])
            self.assertTrue(json["need_content"])
            link, line = next(answers)
            return httpx.Response(200, request=httpx.Request("POST", url),
                                  json={"results": [{"url": link, "content": line}]})

        def respond(request):
            self.assertEqual(str(request.url), endpoint)
            self.assertEqual(request.headers["Authorization"], f"Bearer {provider.name}-key")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "deepseek-flash" if calls == 6 else "gpt-4.1-mini")
            requests.append(body)
            tools = body.get("tools", [])
            if tools and tools[0]["type"] == "function":
                output = dict(type="function_call", id="fc_1", call_id="call_1",
                              name=tools[-1]["name"], arguments=json.dumps({"query": "кафе"}))
            else:
                refs = []
                if tools:
                    url, line = next(answers)
                    text = line + " [ref]"
                    refs = [dict(type="url_citation", url=url, title="ref",
                                 start_index=len(line), end_index=len(text))]
                elif body["text"]["format"]["name"] == "Mentions":
                    web = SECOND in body["input"][-1]["content"]
                    text = json.dumps({"venues": [dict(name="Север", address="Мира 1",
                        url=SECOND if web else FIRST, phone="",
                        excerpt=ARTICLE if web else POST, category="Кафе")]})
                else:
                    text = finding().model_dump_json()
                output = dict(type="message", role="assistant", id="msg_1", status="completed",
                              content=[dict(type="output_text", text=text, annotations=refs)])
            return httpx.Response(200, json=dict(id="resp_1", object="response", created_at=1,
                                  status="completed", model=provider.model, output=[output]))

        with (httpx.Client(transport=httpx.MockTransport(respond)) as http,
              patch("app.discovery.web_search.httpx.post", side_effect=search_response) as post):
            model = provider.chat(http_client=http)
            budget = Budget(calls, 3)
            tools = discovery_tools(model, "city", "Город", 1, TODAY, budget, provider.search())
            result = collect(model, tools, "кафе", budget)
            self.assertEqual(result["failures"], [])
            self.assertEqual({p.source_type for p in result["venues"]}, {"DGIS", "TELEGRAM", "WEB"})
            maps.assert_called_once()
            posts.assert_called_once()
            place = Place("id", "Север", "Мира 1", city="Город", versions=(
                {"source_type": "TELEGRAM", "source_url": FIRST, "excerpt": POST},))
            report = build_graph(model, budget, TODAY, provider.search())(place)
            self.assertCountEqual(report.sources, [FIRST, SECOND, CONTACT])
            self.assertEqual(json.loads(report.evidence)["contact"], CONTACT)
            self.assertEqual(report.finding.business_contact, "info@example.org")
            self.assertEqual((budget.calls, budget.searches), (0, 0))
            self.assertEqual(len(requests), calls)
            self.assertEqual(post.call_count, 9 - calls)
            for request in requests:
                self.assertFalse(request.get("store"))
                if request.get("tools") and request["tools"][0]["type"] == "web_search":
                    self.assertEqual(request["max_tool_calls"], 1)
