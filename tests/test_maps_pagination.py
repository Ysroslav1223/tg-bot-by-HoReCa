import unittest
from datetime import date
from unittest.mock import patch

import httpx

from app.discovery.maps import candidates


def page(start, count, **metadata):
    items = [{"id": i, "name": f"Cafe {i}", "rubrics": [{"name": "Кафе"}]}
             for i in range(start, start + count)]
    return httpx.Response(200, json={"meta": {"code": 200}, "result": {"items": items, **metadata}})


def search(pages=3):
    return [p.id for p in candidates("1", "кафе", pages, date(2026, 6, 16), "test")]


class PaginationTests(unittest.TestCase):
    def test_exact_total_avoids_extra_request(self):
        with patch("app.discovery.maps.httpx.get", side_effect=[page(0, 10, total=10)]) as get:
            self.assertEqual(len(search()), 10)
            self.assertEqual(get.call_count, 1)

    def test_short_last_page_without_total(self):
        with patch("app.discovery.maps.httpx.get", side_effect=[page(0, 10), page(10, 2)]) as get:
            self.assertEqual(search(), list(map(str, range(12))))
            self.assertEqual([call.kwargs["params"]["page"] for call in get.call_args_list], [1, 2])

    def test_page_limit(self):
        with patch("app.discovery.maps.httpx.get", side_effect=[page(0, 10, total=50)]):
            self.assertEqual(len(search(pages=1)), 10)

    def test_no_results(self):
        meta = {"code": 404, "error": {"type": "itemNotFound"}}
        for status in (200, 404):
            with self.subTest(status=status), patch("app.discovery.maps.httpx.get",
                    return_value=httpx.Response(status, json={"meta": meta})):
                self.assertEqual(search(), [])

    def test_end_of_results_preserves_previous_page(self):
        for meta in ({"code": 404}, {"code": 404, "error": {"type": "itemNotFound"}}):
            responses = [page(0, 10), httpx.Response(200, json={"meta": meta})]
            with self.subTest(meta=meta), patch("app.discovery.maps.httpx.get", side_effect=responses):
                self.assertEqual(search(), list(map(str, range(10))))

    def test_unrelated_errors_remain_visible(self):
        for response in (httpx.Response(404, text="Unknown route"), httpx.Response(503),
                         httpx.Response(200, json={"meta": {"code": 403}}),
                         httpx.Response(200, json={"meta": {"code": 404, "error": {"type": "other"}}})):
            with self.subTest(response=response), patch("app.discovery.maps.httpx.get",
                    side_effect=[page(0, 10), response]):
                with self.assertRaises(RuntimeError):
                    search()
