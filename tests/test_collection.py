import unittest
from unittest.mock import Mock, patch

from langchain.tools import tool
from langchain_core.messages import AIMessage

from app.discovery.collect import collect, collect_categories, web_discovery_query
from app.discovery.domain import Category, Place
from app.discovery.matching import group_places


class CollectionTests(unittest.TestCase):
    def test_web_query_includes_city_once(self):
        query = web_discovery_query("Калининград", '"Калининград" рестораны',
                                    "2026-06-16", "2026-12-16")
        self.assertEqual(query, "Калининград рестораны открытие с 2026-06-16 по 2026-12-16")

    def test_three_autonomous_calls_and_partial_failure(self):
        calls = []

        def make_source(name):
            @tool(name, description="Test source")
            def search(query: str):
                calls.append((name, query))
                if name == "search_telegram":
                    raise TimeoutError
                return [Place(name, "Север", "Ленина 10", source_type=name)]
            return search

        def bind(tools, tool_choice, **kwargs):
            self.assertEqual(tool_choice, "required")
            selected = tools[-1].name
            planner = Mock()
            planner.invoke.return_value = AIMessage(content="", tool_calls=[
                {"id": "test", "name": selected, "args": {"query": "кафе"}}])
            return planner

        model = Mock()
        model.bind_tools.side_effect = bind
        names = ["search_maps", "search_telegram", "search_web"]
        result = collect(model, [make_source(name) for name in names], "Find cafes")
        self.assertEqual(calls, [(name, "кафе") for name in reversed(names)])
        self.assertEqual(result["failures"], ["search_telegram"])
        self.assertEqual(len(result["venues"]), 2)
        self.assertEqual(len(group_places(result["venues"])), 1)

    def test_order_does_not_change_group(self):
        a = Place("1", "Север", "Ленина 10", "111")
        b = Place("2", "SEVER", "Ленина 10", "222", source_type="TELEGRAM")
        single = Place("3", "Луна", "Мира 1", source_type="WEB")
        self.assertEqual(group_places([a, b, single]), group_places([single, b, a]))
        self.assertEqual(sorted(map(len, group_places([a, b, single]))), [1, 2])

    def test_graph_reconciles_versions_and_rejects_conflict(self):
        from datetime import date
        from app.discovery.research import ReconciledFinding, build_graph

        urls = ["https://t.me/public_channel/1", "https://venue.example/news"]
        model = Mock()
        model.bind_tools.return_value.invoke.return_value = AIMessage(content="Два сообщения")
        facts = ReconciledFinding(
            opening_month=None, confirmed_city=None, opening_quote=None,
            operating_quote=None, reason=None,
            category="Кафе", independent=True, unresolved_conflict=False,
            opened=date.today(), opening_sources=urls, new_location=True,
            manager=None, role=None, business_contact=None, confirmed_name="Север",
            confirmed_address="Ленина 10", confirmed_phone="222", contact_source=None, official_opening_source=None, operating_source=None)
        model.with_structured_output.return_value.invoke.return_value = facts
        investigate = build_graph(model)
        place = Place("1", "Север", "Ленина 10", "111", versions=(
            {"source_type": "TELEGRAM", "source_url": urls[0], "excerpt": f"Север Ленина 10 открыт {date.today()} тел. 222", "phone": "222"},
            {"source_type": "WEB", "source_url": urls[1], "excerpt": f"Север Ленина 10 начал работу {date.today()}", "phone": "111"}))
        report = investigate(place)
        self.assertEqual(report.place.phone, "222")
        self.assertEqual(report.place.versions, ())
        facts.unresolved_conflict = True
        from app.discovery.domain import ReviewOutcome
        self.assertIs(investigate(place), ReviewOutcome.CONFLICT)

    def test_old_opening_requires_evidence_before_rejection(self):
        from datetime import date
        from app.discovery.domain import ReviewOutcome
        from app.discovery.research import ReconciledFinding, build_graph
        from app.discovery.service import IncompleteResearch

        urls = ["https://first.example/news", "https://second.example/news"]
        model = Mock()
        facts = ReconciledFinding(
            opening_month=None, confirmed_city=None, opening_quote=None,
            operating_quote=None, reason=None,
            category="Кафе", independent=True, unresolved_conflict=False,
            opened=date(2025, 1, 1), opening_sources=urls, new_location=True,
            manager=None, role=None, business_contact=None, confirmed_name="Север",
            confirmed_address="Ленина 10", confirmed_phone=None, contact_source=None,
            official_opening_source=None, operating_source=None)
        model.with_structured_output.return_value.invoke.return_value = facts
        docs = {urls[0]: {"text": "Север Ленина 10 открыт 2025-01-01"},
                urls[1]: {"text": "Север Ленина 10 начал работу 2025-01-01"}}
        investigate = build_graph(model, today=date(2026, 12, 16),
                                  search=Mock(return_value=docs), diagnostics=True)
        place = Place("1", "Север", "Ленина 10")
        self.assertIs(investigate(place), ReviewOutcome.REJECTED)
        docs[urls[1]]["text"] = "Север Ленина 10"
        self.assertIsInstance(investigate(place), IncompleteResearch)


    @patch("app.discovery.collect.collect")
    def test_all_categories_share_one_batch(self, collect_one):
        tools = ["maps", "telegram", "web"]
        collect_one.side_effect = [
            {"venues": [Place("1", "Север", "Ленина 10", category=category)], "failures": []}
            for category in Category
        ]
        batch = collect_categories(Mock(), tools, "Москва", "2026-06-16", "2026-12-16")
        for call, category in zip(collect_one.call_args_list, Category, strict=True):
            self.assertEqual(call.args[1], tools)
            self.assertIn(category.value, call.args[2])
        self.assertEqual(len(batch["venues"]), 4)
        self.assertEqual(len(group_places(batch["venues"])), 1)
