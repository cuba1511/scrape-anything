"""Batería de contrato de las fuentes: lo que cumple toda fuente, comprobado sobre sus respuestas reales guardadas.

El test de cada fuente (scraper/tests/test_sources_<slug>.py) declara una subclase con sus páginas:

    class MiFuenteContract(SourceContract, TestCase):
        adapter_class = MiFuenteSource
        pages = {                                       # URL exacta (con parámetros) → fichero en fixtures/<slug>/
            "https://api.mifuente.com/items?page=1": "items-page-1.json",
            "https://api.mifuente.com/items/123": "item-123.json",      # fichas, si tiene `details`
        }
        expected = "items-page-1"                       # fixtures/<slug>/items-page-1.expected.json
        min_items = 10
        limit = None                                    # con `details`: cuántos (una ficha guardada por cada uno)

Comprueba el registro y los metadatos, que `fetch` pide exactamente páginas guardadas, que cada elemento se entiende y es válido
(id, enlace, título, atributos del esquema), que da exactamente lo de <expected>.expected.json, que una página de bloqueo real
(Cloudflare, DataDome, una de comprobación con 200) es un «no» y que todo se guarda en el catálogo sin errores (dos veces, sin
duplicar). Si un cambio en la fuente mueve lo esperado a propósito: `UPDATE_EXPECTED=1 python manage.py test
scraper.tests.test_sources_<slug>` lo regenera; revisa el diff campo a campo contra la página antes de subirlo.
"""

import json
import os
import re
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal

from catalog import ingest, schema
from catalog.models import Appearance, Item
from scraper import crawl
from scraper.models import Source
from scraper.sources import SOURCES, SourceBlocked, Walk
from scraper.sources.base import KINDS

from .fakes import FIXTURES, fixture_http

BLOCK_PAGES = (("cloudflare.html", 403), ("datadome.html", 403), ("challenge-200.html", 200))
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")


def as_jsonable(value):
    if isinstance(value, dict):
        return {key: as_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [as_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


class SourceContract:
    adapter_class = None
    pages: dict = {}
    expected: str = ""  # Nombre (sin .expected.json) de lo esperado en fixtures/<slug>/
    min_items: int = 1
    max_pages: int = 1  # Páginas por búsqueda que se recorren en el test (las de `pages`)
    limit: int | None = None  # Cuántos elementos se toman. Con `details` hace falta una ficha guardada por cada uno
    blocked_pages_are_no = True  # Para fuentes con kind = "browser" no aplica (no usan SourceHttp)

    def adapter(self, pages=None):
        adapter = self.adapter_class(http=fixture_http(self.adapter_class.slug, pages or self.pages))
        adapter.walk = Walk(max_pages=self.max_pages)
        return adapter

    def fetch_all(self, adapter) -> list:
        payloads = []
        for payload in adapter.fetch():
            if self.limit is not None and len(payloads) >= self.limit:
                break
            if adapter.details:
                payload = adapter.fetch_details(payload)
            payloads.append(payload)
        return payloads

    def parsed(self) -> list:
        adapter = self.adapter()
        return [adapter.parse(payload) for payload in self.fetch_all(adapter)]

    # --- Registro y metadatos ---------------------------------------------------------------------------------------------

    def test_contract_registered(self):
        cls = self.adapter_class
        self.assertIsNotNone(cls, "Falta adapter_class")
        self.assertIs(SOURCES.get(cls.slug), cls, f"{cls.__name__} no está en SOURCES (scraper/sources/__init__.py)")
        self.assertRegex(cls.slug, SLUG)
        self.assertTrue(cls.name, "Hace falta un name")
        self.assertTrue(cls.homepage.startswith("https://") or cls.homepage.startswith("http://"), "homepage")
        self.assertIn(cls.kind, KINDS)
        self.assertTrue(cls.access_note, "access_note: cómo se accede y qué dicen su robots.txt y sus condiciones, con fecha")
        self.assertGreaterEqual(cls.min_interval_hours, 1, "min_interval_hours conservador")
        self.assertGreaterEqual(cls.request_delay, 0.5, "request_delay de al menos medio segundo")
        if cls.backfill_every_days or cls.is_exhaustive:
            self.assertGreater(cls.backfill_max_pages, 0, "Una carga completa necesita backfill_max_pages")
        if cls.details:
            self.assertGreater(cls.details_per_run, 0)
        self.assertTrue(self.pages, "Hace falta al menos una respuesta real guardada en `pages`")

    # --- Traer y leer -----------------------------------------------------------------------------------------------------

    def test_contract_fetch_and_parse(self):
        adapter = self.adapter()
        payloads = self.fetch_all(adapter)
        requested = adapter.http.session.calls
        self.assertTrue(requested, "No ha pedido nada")
        self.assertGreaterEqual(len(payloads), self.min_items, "Da menos elementos de los esperados")
        ids = []
        for payload in payloads:
            json.dumps(payload, default=str)  # Va a Appearance.raw: tiene que poder guardarse
            raw = adapter.parse(payload)
            with self.subTest(external_id=raw.external_id):
                self.assertTrue(str(raw.external_id or "").strip(), "external_id vacío")
                self.assertRegex(raw.url, r"^https?://", "url no absoluta")
                self.assertTrue(str(raw.title or "").strip(), "título vacío")
                unknown = set(raw.attributes) - set(schema.FIELDS_BY_KEY)
                self.assertFalse(unknown, f"Atributos que no están en catalog/schema.py: {sorted(unknown)}")
                if raw.published_at is not None:
                    self.assertIsNotNone(raw.published_at.tzinfo, "published_at sin zona horaria")
            ids.append(str(raw.external_id))
        self.assertEqual(len(ids), len(set(ids)), "external_id repetidos en la misma respuesta")

    def test_contract_expected(self):
        self.assertTrue(self.expected, "Falta `expected`: el nombre de fixtures/<slug>/<expected>.expected.json")
        path = os.path.join(FIXTURES, self.adapter_class.slug, f"{self.expected}.expected.json")
        got = as_jsonable([asdict(raw) for raw in self.parsed()])
        if os.environ.get("UPDATE_EXPECTED") == "1" or not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(got, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            if os.environ.get("UPDATE_EXPECTED") != "1":
                self.fail(f"Creado {path}: revísalo campo a campo contra la página y vuelve a lanzar los tests")
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(got, json.load(handle), "No da lo esperado (UPDATE_EXPECTED=1 lo regenera si el cambio es a propósito)")

    def test_contract_blocked_pages_are_no(self):
        if not self.blocked_pages_are_no or self.adapter_class.kind == "browser":
            return
        first_url = next(iter(self.pages))
        for name, status in BLOCK_PAGES:
            pages = {first_url: (os.path.join(FIXTURES, "_blocked", name), status)}
            with self.subTest(page=name), self.assertRaises(SourceBlocked):
                self.fetch_all(self.adapter(pages))

    # --- Guardar ----------------------------------------------------------------------------------------------------------

    def test_contract_ingest(self):
        crawl.sync_sources()
        source = Source.objects.get(slug=self.adapter_class.slug)
        adapter = self.adapter()
        payloads = self.fetch_all(adapter)
        for attempt in range(2):  # La segunda vez solo actualiza
            stats = ingest.IngestStats()
            for payload in payloads:
                ingest.ingest(source, adapter.parse(payload), stats, payload, signature=adapter.signature(payload))
            with self.subTest(attempt=attempt):
                self.assertEqual(stats.invalid, 0, stats.invalid_samples)
                self.assertFalse(stats.unknown_fields, stats.unknown_fields)
                self.assertEqual(stats.created + stats.updated + stats.out_of_scope, len(payloads))
        self.assertEqual(Appearance.objects.filter(source=source).count(), len(payloads) - stats.out_of_scope)
        self.assertTrue(Item.objects.filter(appearances__source=source).exists() or stats.out_of_scope == len(payloads))
