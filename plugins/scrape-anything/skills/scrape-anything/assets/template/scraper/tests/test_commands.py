"""Los comandos: scrape (y --dry-run), capture_page y reparse."""

import os
import tempfile
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from catalog.models import Item
from catalog.tests.schema_for_tests import TestSchemaMixin
from scraper.capture import anonymize, contact_keys, read_fixture, save_fixture
from scraper.sources import SOURCES

from .fakes import fake_source, make_item


class ScrapeCommandTests(TestSchemaMixin, TestCase):
    def setUp(self):
        super().setUp()
        patcher = patch.dict(SOURCES, {"fake": fake_source(pages=[[make_item(1), make_item(2)]])}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_scrape_guarda(self):
        out = StringIO()
        call_command("scrape", "fake", stdout=out)
        self.assertIn("Correcto", out.getvalue())
        self.assertEqual(Item.objects.count(), 2)
        out = StringIO()
        call_command("scrape", "fake", stdout=out)
        self.assertIn("se rastreó hace poco", out.getvalue())

    def test_dry_run_no_guarda(self):
        out = StringIO()
        call_command("scrape", "fake", "--dry-run", "--limit", "1", stdout=out)
        self.assertIn("[x1] Elemento 1", out.getvalue())
        self.assertNotIn("x2", out.getvalue())
        self.assertEqual(Item.objects.count(), 0)

    def test_fuente_que_no_existe(self):
        with self.assertRaises(CommandError):
            call_command("scrape", "nada", stdout=StringIO())

    def test_reparse(self):
        call_command("scrape", "fake", stdout=StringIO())
        out = StringIO()
        call_command("reparse", stdout=out)
        self.assertIn("2 leídos", out.getvalue())
        call_command("reparse", "--rebuild", "--yes", stdout=StringIO())
        self.assertEqual(Item.objects.count(), 2)


class CaptureTests(SimpleTestCase):
    def test_anonimiza_contactos(self):
        page = ('<a href="tel:+34 600 123 456">llamar</a> <a href="https://wa.me/34600123456">wa</a> escribe a ana@example.org '
                '{"phone": "600 123 456", "contactName": "Ana López"} data-phone="600123456" AIzaSyA-1234567890abcdefghijklmnopqrstuv')
        clean, counts = anonymize(page, redact_keys=["contactName"])
        for secret in ("600 123 456", "600123456", "ana@example.org", "Ana López", "AIzaSyA"):
            self.assertNotIn(secret, clean)
        self.assertEqual(counts["emails"], 1)
        self.assertIn("contactName", contact_keys(page))
        self.assertNotIn("author", contact_keys('{"author": {"name": "Albert Einstein"}}'), "Un objeto: importan sus claves de dentro")

    def test_etiquetas_xml_con_nombres(self):
        self.assertIn("author", contact_keys("<item><title>x</title><author>Ana López</author></item>"))
        self.assertIn("dc:creator", contact_keys("<item><dc:creator>Ana</dc:creator></item>"))

    def test_desde_un_fichero_ya_bajado_no_pide_nada(self):
        from scraper.management.commands import capture_page

        source = os.path.join(tempfile.mkdtemp(), "response.xml")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write("<rss><channel><item><title>A</title><author>ana@example.org</author></item></channel></rss>")
        out = StringIO()
        with patch.object(capture_page.SourceHttp, "get_text", side_effect=AssertionError("no debería pedir nada")), \
                patch.object(capture_page, "save_fixture", return_value="/tmp/feed.xml") as saved:
            call_command("capture_page", "x", "https://e.com/feed.rss", "feed.xml", "--from-file", source, stdout=out)
        text = saved.call_args.args[2]
        self.assertNotIn("ana@example.org", text)
        self.assertIn("1 emails anonimizados", out.getvalue())

    def test_redact_que_no_cambia_nada_avisa(self):
        from scraper.management.commands import capture_page

        out = StringIO()
        with patch.object(capture_page.SourceHttp, "get_text", return_value='{"author": {"name": "Einstein"}}'), \
                patch.object(capture_page, "save_fixture", return_value="/tmp/x.json"):
            call_command("capture_page", "x", "https://e.com/a", "a.json", "--redact", "author", stdout=out)
        self.assertIn("--redact author no ha cambiado nada", out.getvalue())

    def test_guarda_con_gzip_si_es_grande(self):
        root = tempfile.mkdtemp()
        small = save_fixture("x", "a.html", "<p>hola</p>", root=root)
        big = save_fixture("x", "b.html", "x" * 300_000, root=root)
        self.assertTrue(small.endswith("a.html"))
        self.assertTrue(big.endswith("b.html.gz"))
        self.assertEqual(len(read_fixture(big)), 300_000)
        self.assertTrue(os.path.exists(small))
