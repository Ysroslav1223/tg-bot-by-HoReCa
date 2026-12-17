import os
import unittest
from dataclasses import asdict, replace
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from app.discovery.domain import Category, Place, ReviewOutcome
from app.discovery.local import collect_local, evidence, verify_pair
from app.discovery.service import IncompleteResearch

TODAY = date(2026, 12, 17)
CARD = Place("42", "Тонет, кафе", "проспект Мира, 57", city="Калининград", category=Category.CAFE)
URL = "https://t.me/local_food/5"
TEXT = "Сегодня открылось кафе «ТОНÉТ». 📍Калининград, проспект Мира, 57"


def verify(*texts):
    versions = [asdict(CARD)]
    for i, text in enumerate(texts):
        post = Place(URL + str(i), source_type="TELEGRAM", source_url=URL + str(i),
                     published_at="2026-08-06T14:00:00+00:00", excerpt=text)
        versions.append(asdict(post))
    return verify_pair(replace(CARD, versions=tuple(versions)), TODAY)


class LocalVerification(unittest.TestCase):
    def test_digest(self):
        article = "Открылось кафе «А». 📍Калининград, Ленина, 10 " + TEXT
        article += " Открылся ресторан «Б». 📍Калининград, Мира, 5"
        report = verify(article)
        self.assertEqual(report.finding.opened, date(2026, 8, 6))
        self.assertEqual(report.sources, [URL + "0", "https://2gis.ru/firm/42"])
        self.assertTrue(report.qualifies(TODAY))

    def test_post_date_is_not_opening_date(self):
        result = verify(TEXT.replace("Сегодня ", ""))
        self.assertTrue(result.probable and result.qualifies(TODAY))
        self.assertIsNone(result.finding.opened)
        self.assertEqual(result.opening_hint, date(2026, 8, 6))

    def test_explicit_and_conflicting_dates(self):
        report = verify(TEXT.replace("Сегодня", "В июле 2026 года"))
        self.assertEqual(report.finding.opening_month, "2026-07")
        self.assertIsNone(report.finding.opened)
        self.assertEqual(verify(TEXT, TEXT.replace("Сегодня", "5 августа 2026")), ReviewOutcome.CONFLICT)
        self.assertEqual(verify(TEXT.replace("Сегодня", "Вчера")).finding.opened, date(2026, 8, 5))
        self.assertIsInstance(verify(TEXT.replace("Сегодня", "В июне 2026")), IncompleteResearch)

    def test_wrong_location_announcements_and_reopening(self):
        for old, new in [("57", "570"), ("57", "57А"), ("57", "57/2"), ("57", "57 к 2"),
                         ("Калининград", "Гурьевск"), ("открылось", "откроется"),
                         ("открылось", "не открылось"), ("открылось", "открылось после ремонта")]:
            with self.subTest(new=new):
                self.assertFalse(list(evidence(CARD, TEXT.replace(old, new))))

    @patch.dict(os.environ, {"DGIS_API_KEY": "test"}, clear=True)
    @patch("app.discovery.local.collect_posts")
    @patch("app.discovery.local.candidates")
    def test_collect_once_without_model(self, maps, posts):
        args = SimpleNamespace(query=None, city_id="1", city=CARD.city, pages=5,
                               limit=5, skip_telegram=False)
        maps.return_value = [CARD]
        posts.return_value = {URL: {"published": "2026-08-06T14:00:00Z", "text": TEXT}}
        places, failures = collect_local(args, TODAY)
        self.assertFalse(failures)
        self.assertEqual(len(places), 2)
        self.assertEqual(places[1].source_url, URL)
        posts.assert_called_once()
        self.assertEqual(maps.call_count, 4)

    def test_unrelated_date(self):
        article = TEXT.replace("Сегодня открылось", "Открылось").replace("📍", "Вечеринка 1 августа 2026. 📍")
        self.assertIsInstance(verify(article), IncompleteResearch)

    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires TEST_DATABASE_URL")
    def test_persistence_priority_and_repeat(self):
        import psycopg
        from app.discovery.service import Discovery
        from app.discovery.storage import PostgresLeads
        with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            db.execute("CREATE SCHEMA local_verify_test")
            db.execute("SET LOCAL search_path TO local_verify_test")
            store = PostgresLeads(db, demo=False)
            engine = Discovery(store, lambda place: verify_pair(place, TODAY), TODAY, diagnostics=True)
            other = replace(CARD, id="43", name="Другое кафе", address="Мира 2")
            post = replace(CARD, id=URL, source_type="TELEGRAM", source_url=URL,
                           excerpt=TEXT.replace("Сегодня ", ""), published_at="2026-08-06T14:00:00Z")
            self.assertTrue(list(engine.run([other, CARD, post], 1))[0].probable)
            self.assertEqual(db.execute("SELECT status FROM verification_results").fetchone()[0],
                             "PROBABLE")
            update = replace(post, id=URL+"1", source_url=URL+"1", excerpt=TEXT)
            self.assertEqual(len(list(engine.run([CARD, update], 1))), 1)
            self.assertFalse(list(engine.run([CARD, update], 1)))
            self.assertEqual(db.execute("SELECT count(*) FROM organizations WHERE status='VERIFIED'").fetchone()[0], 1)
