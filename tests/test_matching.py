import unittest

from app.discovery.domain import Place
from app.discovery.matching import group_places, matches


class MatchingTests(unittest.TestCase):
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
