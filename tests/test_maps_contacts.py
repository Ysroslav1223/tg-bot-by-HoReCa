import unittest
from datetime import date
from unittest.mock import patch

import httpx

from app.discovery.maps import candidates


def search(*records):
    items = [{"id": i, "name": "Север", "rubrics": [{"name": "Кафе"}], **record}
             for i, record in enumerate(records)]
    response = httpx.Response(200, json={"meta": {"code": 200}, "result": {"items": items}})
    with patch("app.discovery.maps.httpx.get", return_value=response) as get:
        places = list(candidates("1", "кафе", 1, date(2026, 6, 16), "test"))
    return places, get.call_args.kwargs["params"]["fields"].split(",")


class ContactTests(unittest.TestCase):
    def test_requests_contacts_and_rubrics_even_if_no_contacts_returned(self):
        places, fields = search({})
        self.assertIn("items.rubrics", fields)
        self.assertIn("items.contact_groups", fields)
        self.assertEqual(places[0].phone, "")

    def test_first_nonempty_phone_across_groups(self):
        places, _ = search({"contact_groups": [
            {"contacts": [{"type": "website", "value": "https://example.org"},
                          {"type": "phone", "value": " "}]},
            {"contacts": [{"type": "phone", "value": " +74957953795 ", "text": "display"},
                          {"type": "phone", "value": "+74957953796"}]},
        ]})
        self.assertEqual(places[0].phone, "+74957953795")
        self.assertEqual(places[0].business_links, ("https://example.org",))

    def test_missing_and_empty_contacts_keep_card(self):
        places, _ = search({"contact_groups": None}, {"contact_groups": [{"contacts": None}]},
                           {"contact_groups": [{"contacts": [{"type": "phone", "value": None}]}]})
        self.assertEqual([place.phone for place in places], ["", "", ""])

    def test_display_phone_if_value_missing(self):
        places, _ = search({"contact_groups": [
            {"contacts": [{"type": "phone", "text": "+7 (495) 795-37-95"}]},
        ]})
        self.assertEqual(places[0].phone, "+7 (495) 795-37-95")
