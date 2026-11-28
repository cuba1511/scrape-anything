"""De un RawItem al catálogo: validar, normalizar con el esquema, juntar duplicados entre fuentes y quedarse con lo mejor."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from catalog import ingest, schema
from catalog.models import Appearance, Item
from scraper.models import Source
from scraper.sources import RawItem

from .schema_for_tests import TestSchemaMixin


def raw(external_id="1", **changes) -> RawItem:
    values = {"external_id": external_id, "url": f"https://a.example/{external_id}", "title": f"Libro {external_id}", "price": "10,50 €",
              "currency": "EUR", "attributes": {"upc": f"u{external_id}", "rating": "3"}}
    values.update(changes)
    return RawItem(**values)


class IngestTests(TestSchemaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.a = Source.objects.create(slug="a", name="Fuente A")
        self.b = Source.objects.create(slug="b", name="Fuente B")

    def save(self, source, item, **kwargs):
        stats = ingest.IngestStats()
        result = ingest.ingest(source, item, stats, {"id": item.external_id}, **kwargs)
        return result, stats

    def test_guarda_normalizado(self):
        item, stats = self.save(self.a, raw(description="<p>Hola <script>x()</script></p>", tags=["  Uno ", "uno", "Dos"]))
        self.assertEqual(stats.created, 1)
        self.assertEqual((item.price, item.currency), (Decimal("10.50"), "EUR"))
        self.assertEqual(item.attributes, {"upc": "u1", "rating": 3})
        self.assertNotIn("script", item.description_html)
        self.assertEqual(item.description_text, "Hola")
        self.assertEqual(item.tags, ["Uno", "uno", "Dos"])
        self.assertIn("libro 1", Item.objects.get().search_text)

    def test_lo_invalido_no_se_guarda_y_se_cuenta(self):
        for bad in (raw(url="ftp://x"), raw(title="  "), raw(external_id="")):
            _, stats = self.save(self.a, bad)
            self.assertEqual(stats.invalid, 1)
        self.assertFalse(Item.objects.exists())

    def test_la_misma_aparicion_actualiza(self):
        self.save(self.a, raw())
        item, stats = self.save(self.a, raw(price="9,99 €"))
        self.assertEqual((stats.created, stats.updated), (0, 1))
        self.assertEqual(Item.objects.count(), 1)
        self.assertEqual(item.price, Decimal("9.99"))

    def test_mismo_elemento_en_dos_fuentes(self):
        first, _ = self.save(self.a, raw("1", price="12,00 €"))
        second, stats = self.save(self.b, raw("zz", url="https://b.example/zz", title="Libro 1 (tapa blanda)", price="10,00 €",
                                              attributes={"upc": "u1", "rating": "5"}))
        self.assertEqual(first.pk, second.pk, "Mismo UPC: el mismo elemento")
        self.assertEqual((stats.updated, stats.joined), (1, 1), "Se ha juntado con lo de otra fuente")
        _, again = self.save(self.b, raw("zz", url="https://b.example/zz", price="10,00 €", attributes={"upc": "u1", "rating": "5"}))
        self.assertEqual((again.updated, again.joined), (1, 0), "La segunda vez ya es suya: no cuenta como juntada")
        item = Item.objects.get()
        self.assertEqual(item.appearances.count(), 2)
        self.assertEqual(item.title, "Libro 1", "Manda el primero")
        self.assertEqual(item.price, Decimal("10.00"), "El precio más bajo entre sus fuentes")
        self.assertEqual(item.attributes["rating"], 5, "rating se mezcla con max")
        self.assertIn("fuente b", item.search_text)

    def test_dos_de_la_misma_fuente_que_se_juntan_se_avisan(self):
        self.save(self.a, raw("1"))
        item, stats = self.save(self.a, raw("2", url="https://a.example/2", attributes={"upc": "u1"}))
        self.assertEqual((stats.updated, stats.joined, stats.same_source), (1, 0, 1), "No es un duplicado de otra fuente: es una pista")
        self.assertTrue(stats.same_source_samples)
        self.assertEqual(Item.objects.count(), 1)

    def test_sin_clave_no_se_junta_entre_fuentes(self):
        self.save(self.a, raw("1", attributes={}))
        self.save(self.b, raw("1", url="https://b.example/1", attributes={}))
        self.assertEqual(Item.objects.count(), 2)

    def test_la_descripcion_mas_larga_y_lo_que_faltaba(self):
        self.save(self.a, raw("1", description="Corta", image_url=""))
        self.save(self.b, raw("2", url="https://b.example/2", description="Una descripción bastante más larga", image_url="https://b.example/i.jpg",
                              attributes={"upc": "u1"}))
        item = Item.objects.get()
        self.assertEqual(item.description_text, "Una descripción bastante más larga")
        self.assertEqual(item.image_url, "https://b.example/i.jpg")

    def test_fuera_de_ambito(self):
        with patch.object(schema, "in_scope", lambda item: (False, "no es un libro")):
            _, stats = self.save(self.a, raw())
        self.assertEqual((stats.out_of_scope, stats.out_of_scope_samples), (1, ["no es un libro"]))
        self.assertFalse(Item.objects.exists())

    def test_atributos_desconocidos_se_avisan(self):
        _, stats = self.save(self.a, raw(attributes={"upc": "u1", "color": "rojo"}))
        self.assertEqual(stats.unknown_fields, ["color"])
        self.assertNotIn("color", Item.objects.get().attributes)

    def test_sin_fecha_de_la_fuente_no_se_inventa(self):
        item, _ = self.save(self.a, raw("1"))
        self.assertFalse(item.has_published_date)
        older = timezone.now() - timedelta(days=10)
        item, _ = self.save(self.b, raw("2", url="https://b.example/2", published_at=older, attributes={"upc": "u1"}))
        self.assertTrue(item.has_published_date, "La primera fecha real que da una fuente sustituye a «visto por primera vez»")
        self.assertEqual(item.published_at, older)

    def test_fecha_futura_se_deja_en_ahora(self):
        item, _ = self.save(self.a, raw(published_at=timezone.now() + timedelta(days=3)))
        self.assertLessEqual(item.published_at, timezone.now())

    def test_precios_raros(self):
        item, _ = self.save(self.a, raw(price="-5"))
        self.assertIsNone(item.price)
        self.assertEqual(item.currency, "", "Sin precio no hay moneda")

    def test_vistos_sin_cambios(self):
        self.save(self.a, raw())
        old = timezone.now() - timedelta(days=30)
        Item.objects.update(last_seen_at=old, is_active=False)
        Appearance.objects.update(last_seen_at=old)
        self.assertEqual(ingest.touch(self.a, ["1"]), 1)
        item = Item.objects.get()
        self.assertTrue(item.is_active)
        self.assertGreater(item.last_seen_at, old)

    @override_settings(ITEMS_STALE_AFTER_DAYS=14)
    def test_retira_lo_que_nadie_enseña(self):
        self.save(self.a, raw("1"))
        self.save(self.a, raw("2", expires_at=timezone.now() - timedelta(days=1)))
        self.save(self.a, raw("3"))
        Item.objects.filter(appearances__external_id="3").update(last_seen_at=timezone.now() - timedelta(days=20))
        self.assertEqual(ingest.expire_stale(), 2)
        self.assertEqual(list(Item.objects.filter(is_active=True).values_list("appearances__external_id", flat=True)), ["1"])
        self.save(self.a, raw("3"))
        self.assertTrue(Item.objects.get(appearances__external_id="3").is_active, "Si vuelve a salir, se reactiva")

    def test_precio_en_la_moneda_mas_comun(self):
        self.save(self.a, raw("1", price="100", currency="USD"))
        self.save(self.b, raw("x", url="https://b.example/x", price="90", currency="EUR", attributes={"upc": "u1"}))
        self.assertEqual((Item.objects.get().price, Item.objects.get().currency), (Decimal("100.00"), "USD"), "Empate: manda la que ya tenía")
