"""Ayudantes de lectura (scraper/sources/parsing.py)."""

from django.test import SimpleTestCase

from scraper.sources import SourceBlocked, SourceError
from scraper.sources.parsing import (
    attr_of, dig, embedded_json, js_literal, json_ld, looks_blocked, next_data, parse_feed, script_json, slug_from_url, soup, stable_id,
    text_of,
)


class EmbeddedTests(SimpleTestCase):
    def test_next_data(self):
        html = '<script id="__NEXT_DATA__" type="application/json">{"props": {"pageProps": {"items": [1, 2]}}}</script>'
        self.assertEqual(dig(next_data(html), "props", "pageProps", "items", 1), 2)

    def test_script_json_distingue_bloqueo_de_pagina_cambiada(self):
        with self.assertRaises(SourceBlocked):
            script_json("<html><head><title>Just a moment...</title></head></html>", "__initial_props__")
        with self.assertRaises(SourceError) as caught:
            script_json("<html><body>otra cosa</body></html>", "__initial_props__", "https://e.com/x")
        self.assertNotIsInstance(caught.exception, SourceBlocked)
        self.assertIn("¿ha cambiado la página?", str(caught.exception))

    def test_embedded_json_parse_y_literal(self):
        html = 'window.__INITIAL_PROPS__ = JSON.parse("{\\"a\\": [1, 2], \\"b\\": \\"x\\"}"); window.__STATE__ = {"c": 3};'
        self.assertEqual(embedded_json(html, "__INITIAL_PROPS__"), {"a": [1, 2], "b": "x"})
        self.assertEqual(embedded_json(html, "__STATE__"), {"c": 3})
        self.assertIsNone(embedded_json(html, "__NADA__"))

    def test_js_literal_no_se_corta_con_texto_dentro(self):
        html = 'var search_all_data=[{"t": "hay ]; aquí"}, {"t": "b"}]; var otra = 1;'
        self.assertEqual(len(js_literal(html, "search_all_data")), 2)

    def test_json_ld(self):
        html = ('<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "Product", "name": "A"}, '
                '{"@type": "BreadcrumbList"}]}</script><script type="application/ld+json">[{"@type": "Product", "name": "B"}]</script>')
        self.assertEqual([item["name"] for item in json_ld(html, "Product")], ["A", "B"])
        self.assertEqual(len(json_ld(html)), 3)


class FeedTests(SimpleTestCase):
    def test_rss(self):
        xml = ("<?xml version='1.0'?><rss xmlns:media='http://search.yahoo.com/mrss/'><channel><item><title>Uno</title><link>https://e.com/1</link>"
               "<guid>g1</guid><pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate><category>a</category><category>b</category>"
               "<media:content url='https://e.com/1.jpg'/></item></channel></rss>")
        item = parse_feed(xml)[0]
        self.assertEqual((item["title"], item["link"], item["guid"], item["categories"], item["image"]),
                         ("Uno", "https://e.com/1", "g1", ["a", "b"], "https://e.com/1.jpg"))

    def test_atom(self):
        xml = ("<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>Dos</title><link rel='alternate' href='https://e.com/2'/>"
               "<id>tag:e.com,2024:2</id><updated>2024-01-01T10:00:00Z</updated></entry></feed>")
        item = parse_feed(xml)[0]
        self.assertEqual((item["title"], item["link"], item["id"]), ("Dos", "https://e.com/2", "tag:e.com,2024:2"))

    def test_xml_peligroso_o_roto(self):
        bomb = '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><rss><channel><item><title>&lol2;</title></item></channel></rss>'
        with self.assertRaises(Exception):
            parse_feed(bomb)
        with self.assertRaises(SourceError):
            parse_feed("<rss><channel>")


class HtmlTests(SimpleTestCase):
    def test_selectores(self):
        page = soup('<div class="card"><h3> Título  <b>uno</b></h3><a class="more" href="/x">ver</a></div>')
        card = page.select_one(".card")
        self.assertEqual(text_of(card, "h3"), "Título uno")
        self.assertEqual(attr_of(card, "a.more", "href"), "/x")
        self.assertEqual(text_of(card, ".no-existe", default="—"), "—")

    def test_id_estable_para_elementos_sin_id(self):
        first = stable_id("Albert Einstein", "“The world as we have created it is a process of our thinking.”")
        again = stable_id("albert einstein", "The world as we have created it is a process of our thinking")
        self.assertEqual(first, again, "Sin mayúsculas, tildes ni signos: el mismo id")
        self.assertEqual(len(first), 16)
        self.assertNotEqual(first, stable_id("Albert Einstein", "Otra cita"))

    def test_slug_de_la_url(self):
        self.assertEqual(slug_from_url("https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"), "a-light-in-the-attic_1000")
        self.assertEqual(slug_from_url("https://e.com/pisos/12345/"), "12345")

    def test_bloqueo(self):
        self.assertTrue(looks_blocked("<title>Attention Required! | Cloudflare</title>"))
        self.assertFalse(looks_blocked("<title>Pisos en venta</title>" + "<p>x</p>" * 30000 + "geo.captcha-delivery.com"))
