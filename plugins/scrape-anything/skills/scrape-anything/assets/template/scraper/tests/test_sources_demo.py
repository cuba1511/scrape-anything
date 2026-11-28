"""La fuente de ejemplo (books.toscrape.com) con sus páginas reales guardadas. Bórralo junto con la fuente."""

from django.test import SimpleTestCase, TestCase

from scraper.sources.demo import DemoSource, page_url, parse_detail, parse_list

from .contract import SourceContract
from .fakes import FIXTURES

BASE = "https://books.toscrape.com/catalogue/"


def read(name: str) -> str:
    with open(f"{FIXTURES}/demo/{name}", encoding="utf-8") as handle:
        return handle.read()


class DemoContract(SourceContract, TestCase):
    adapter_class = DemoSource
    pages = {
        page_url(1): "catalogue-page-1.html",
        f"{BASE}a-light-in-the-attic_1000/index.html": "detail-a-light-in-the-attic.html",
        f"{BASE}tipping-the-velvet_999/index.html": "detail-tipping-the-velvet.html",
    }
    expected = "catalogue-page-1"
    limit = 2  # Los dos primeros libros del listado, cada uno con su ficha guardada
    min_items = 2


class DemoParsingTests(SimpleTestCase):
    def test_listado(self):
        books, has_next = parse_list(read("catalogue-page-1.html"), page_url(1))
        self.assertEqual(len(books), 20)
        self.assertTrue(has_next)
        first = books[0]
        self.assertEqual(first["external_id"], "a-light-in-the-attic_1000")
        self.assertEqual(first["title"], "A Light in the Attic", "El título completo, no el recortado del enlace")
        self.assertEqual(first["url"], f"{BASE}a-light-in-the-attic_1000/index.html")
        self.assertEqual(first["price_text"], "£51.77")
        self.assertEqual(first["rating"], 3)

    def test_ultima_pagina(self):
        books, has_next = parse_list(read("catalogue-page-50.html"), page_url(50))
        self.assertEqual(len(books), 20)
        self.assertFalse(has_next)

    def test_ficha(self):
        detail = parse_detail(read("detail-sharp-objects.html"), f"{BASE}sharp-objects_997/index.html")
        self.assertEqual(detail["category"], "Mystery")
        self.assertEqual(detail["upc"], "e00eb4fd7b871a48")
        self.assertEqual(detail["stock"], 20)
        self.assertEqual(detail["availability"], "In stock")
        self.assertEqual(detail["rating"], 4)
        self.assertTrue(detail["description"].startswith("WICKED above her hipbone"))
        self.assertFalse(detail["description"].endswith("...more"))
        self.assertTrue(detail["image"].startswith("https://books.toscrape.com/media/cache/"))

    def test_precio_en_libras(self):
        raw = DemoSource().parse({"external_id": "x", "url": "https://books.toscrape.com/x", "title": "X", "price_text": "£51.77"})
        self.assertEqual((str(raw.price), raw.currency), ("51.77", "GBP"))
