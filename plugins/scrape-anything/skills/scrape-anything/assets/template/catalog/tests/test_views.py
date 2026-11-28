"""El catálogo en la web y en la API: los mismos filtros y los mismos datos."""

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalog import ingest
from catalog.models import Item
from scraper.models import Source
from scraper.sources import RawItem

from .schema_for_tests import TestSchemaMixin


class CatalogViewsTests(TestSchemaMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.a = Source.objects.create(slug="a", name="Fuente A")
        self.b = Source.objects.create(slug="b", name="Fuente B")
        for index, (source, price, rating, availability) in enumerate([(self.a, "10", 2, "In stock"), (self.a, "30", 5, "In stock"),
                                                                       (self.b, "20", 4, "Agotado")]):
            ingest.ingest(source, RawItem(external_id=str(index), url=f"https://e.com/{index}", title=f"Libro número {index}", price=price,
                                          currency="GBP", category="Poesía" if index else "Misterio",
                                          attributes={"upc": f"u{index}", "rating": rating, "availability": availability}),
                          ingest.IngestStats(), {"i": index})

    def api(self, **params):
        response = self.client.get(reverse("catalog:api_items"), params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_listado_y_ficha(self):
        response = self.client.get(reverse("catalog:list"))
        self.assertContains(response, "Libro número 1")
        self.assertContains(response, f"3 {response.context['ITEMS_LABEL']}")
        item = Item.objects.get(appearances__external_id="1")
        response = self.client.get(reverse("catalog:detail", args=[item.pk]))
        self.assertContains(response, "Ver en Fuente A")
        self.assertContains(response, "Valoración")

    def test_busqueda_sin_tildes(self):
        self.assertEqual(self.api(q="numero 2")["count"], 1)
        self.assertEqual(self.api(q="poesia")["count"], 2)

    def test_filtros_comunes_y_del_esquema(self):
        self.assertEqual(self.api(source="b")["count"], 1)
        self.assertEqual(self.api(price_min="15", price_max="25")["count"], 1)
        self.assertEqual(self.api(rating_min="4")["count"], 2)
        self.assertEqual(self.api(availability="Agotado")["count"], 1)
        self.assertEqual(self.api(category="Misterio")["count"], 1)
        self.assertEqual(self.api(rating_min="no-es-un-numero")["count"], 3, "Un filtro roto no da un error: da todos")

    def test_orden_por_precio(self):
        prices = [row["price"] for row in self.api(sort="price")["results"]]
        self.assertEqual(prices, ["10.00", "20.00", "30.00"])

    def test_los_retirados_no_salen_salvo_que_se_pidan(self):
        Item.objects.filter(appearances__external_id="0").update(is_active=False)
        self.assertEqual(self.api()["count"], 2)
        self.assertEqual(self.api(inactive="1")["count"], 3)

    def test_la_web_y_la_api_coinciden(self):
        response = self.client.get(reverse("catalog:list"), {"rating_min": "4"})
        web = [card["data"]["id"] for card in response.context["cards"]]
        api = [row["id"] for row in self.api(rating_min="4")["results"]]
        self.assertEqual(web, api)

    def test_api_de_un_elemento_y_de_las_fuentes(self):
        item = Item.objects.get(appearances__external_id="2")
        data = self.client.get(reverse("catalog:api_item", args=[item.pk])).json()
        self.assertEqual((data["title"], data["sources"][0]["slug"]), ("Libro número 2", "b"))
        self.assertIsNone(data["published_at"], "Ninguna fuente dijo cuándo se publicó")
        self.assertContains(self.client.get(reverse("catalog:detail", args=[item.pk])), "Visto por primera vez")
        sources = self.client.get(reverse("catalog:api_sources")).json()["sources"]
        self.assertIsInstance(sources, list)

    def test_paginacion_que_se_sale(self):
        self.assertEqual(self.client.get(reverse("catalog:list"), {"page": "999"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalog:list"), {"page": "x"}).status_code, 200)
