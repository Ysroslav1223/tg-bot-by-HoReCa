import unittest
from datetime import date
from unittest.mock import patch

from app.discovery.domain import Category
from app.discovery.maps import candidates, map_category


class MapCategoryTests(unittest.TestCase):
    def test_primary_wins_in_any_order(self):
        hotel = {"name": "Гостиницы", "kind": "primary"}
        restaurant = {"name": "Рестораны", "kind": "additional"}
        for rubrics in ([hotel, restaurant], [restaurant, hotel]):
            self.assertEqual(map_category({"rubrics": rubrics}), Category.HOTEL)

    def test_unmarked_rubrics_and_aliases(self):
        for name, category in [(" КОФЕЙНИ ", Category.CAFE), ("Глэмпинги", Category.GLAMPING),
                               ("Рестораны", Category.RESTAURANT), ("Отели", Category.HOTEL)]:
            with self.subTest(name=name):
                self.assertEqual(map_category({"rubrics": [{"name": name}]}), category)

    def test_missing_or_ambiguous_categories(self):
        for rubrics in ([], None, [{"name": "Кафе", "kind": "additional"}],
                        [{"name": "Кафе"}, {"name": "Рестораны"}],
                        [{"name": "АЗС"}, {"name": "Кафе"}],
                        [{"name": "Кафе", "kind": "primary"},
                         {"name": "Отели", "kind": "primary"}]):
            with self.subTest(rubrics=rubrics):
                self.assertIsNone(map_category({"rubrics": rubrics}))

    @patch("app.discovery.maps.httpx.get")
    def test_candidates_exclude_non_horeca(self, get):
        cafe = {"name": "Кафе", "kind": "additional"}
        items = [
            {"id": 1, "name": "Топливо", "rubrics": [{"name": "АЗС", "kind": "primary"}, cafe]},
            {"id": 2, "name": "Север", "rubrics": [{"name": "Кафе", "kind": "primary"}]},
        ]
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"meta": {"code": 200}, "result": {"items": items}}
        places = list(candidates("1", "кафе", 1, date(2026, 6, 16), "test"))
        self.assertEqual(get.call_args.kwargs["params"]["opened_after_date"], "2026-06-15")
        self.assertEqual([(p.id, p.category) for p in places], [("2", Category.CAFE)])
