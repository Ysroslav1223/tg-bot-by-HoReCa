import unittest

from app.discovery.domain import Place
from app.discovery.matching import group_places, matches


class MatchingTests(unittest.TestCase):
    def test_shared_phone_is_not_enough_for_distinct_map_cards(self):
        for source in ("DGIS", "YANDEX_MAPS"):
            first = Place("a", "Север", "Ленина 10", "89991234567", source_type=source)
            partial = Place("b", "Север", phone="+79991234567", source_type=source)
            post = Place("post", "Север", "Ленина 10", "89991234567", source_type="TELEGRAM")
            with self.subTest(source=source):
                self.assertFalse(matches(first, partial))
                self.assertFalse(matches(partial, first))
                groups = group_places([post, partial, first])
                self.assertCountEqual([set(p.id for p in group) for group in groups],
                                      [{"a", "post"}, {"b"}])

    def test_same_map_id_survives_missing_address(self):
        self.assertTrue(matches(Place("a", "Север", "Ленина 10", "123"),
                                Place("a", "Север", phone="123")))

    def test_distinct_cards_with_different_phones_at_one_address(self):
        self.assertFalse(matches(Place("a", "Север", "Ленина 10", "123"),
                                 Place("b", "Север", "Ленина 10", "456")))

    def test_partial_records_and_variants(self):
        cards = [
            Place("1", "Север", "ул. Ленина, 10", "+7 (999) 123-45-67"),
            Place("2", "SEVER", "Ленина, д. 10", source_type="TELEGRAM"),
            Place("3", "Ресторан Север", phone="89991234567", source_type="NEWS"),
            Place("4", address="Ленина 10", phone="9991234567"),
        ]
        self.assertEqual(len(group_places(reversed(cards))), 1)

    def test_branches_and_insufficient_evidence(self):
        a = Place("1", "Север", "Ленина 10", "123", "Москва")
        b = Place("2", "Север", "Ленина 11", "123", "Москва")
        c = Place("3", "Север", "Ленина 10", "123", "Казань")
        shared = Place("4", "Север", phone="123")
        self.assertEqual(len(group_places([shared, a, b, c])), 4)
        self.assertFalse(matches(a, Place("1", "Север", source_type="NEWS")))
        self.assertFalse(matches(a, Place("5", "Север", "Ленина 10/1")))
