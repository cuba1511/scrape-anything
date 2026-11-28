"""Tests del reconocimiento (scripts/recon.py), sin red: robots.txt, protección, lectura del HTML y veredictos.

    python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
RECON = os.path.join(HERE, "..", "plugins", "scrape-anything", "skills", "scrape-anything", "scripts", "recon.py")
spec = importlib.util.spec_from_file_location("recon", RECON)
recon = importlib.util.module_from_spec(spec)
sys.modules["recon"] = recon
spec.loader.exec_module(recon)


def response(url, status=200, text="", content_type="text/html; charset=utf-8", headers=None, cookies=None, final_url=None):
    all_headers = {"content-type": content_type, **(headers or {})}
    return recon.Response(url=url, final_url=final_url or url, status=status, headers=all_headers, cookies=cookies or [],
                          body=text.encode(), text=text, content_type=content_type.split(";")[0])


class FakeClient(recon.Client):
    """Sirve respuestas preparadas y apunta qué se ha pedido."""

    def __init__(self, pages):
        super().__init__("TestBot/1.0 (source check)", delay=0)
        self.pages = pages
        self.calls = []

    def get(self, url, accept="", max_bytes=recon.MAX_BYTES):
        self.calls.append(url)
        self.requests_made += 1
        if url in self.pages:
            return self.pages[url]
        return response(url, status=404, text="not found", content_type="text/plain")


def run(pages, url, **options):
    out = tempfile.mkdtemp()
    client = FakeClient(pages)
    ctx = recon.Context(client=client, bot="TestBot", out=out, **options)
    return recon.analyze(ctx, 1, url), client, out


LONG_TEXT = " ".join(["Contenido real de la página con suficiente texto para no parecer una aplicación vacía."] * 40)


class RobotsTests(unittest.TestCase):
    ROBOTS = """
    # comentario
    User-agent: *
    Disallow: /private
    Disallow: /*?filter=
    Disallow: /*.pdf$
    Allow: /private/public
    Crawl-delay: 5

    User-agent: TestBot
    User-agent: OtherBot
    Disallow: /only-for-testbot
    Disallow:

    User-agent: GPTBot
    Disallow: /

    User-agent: ClaudeBot
    Disallow: /

    Sitemap: https://example.com/sitemap.xml
    """

    def setUp(self):
        self.groups, self.sitemaps = recon.parse_robots(self.ROBOTS)

    def allowed(self, token, path):
        rules, _, _ = recon.rules_for(self.groups, token)
        return recon.is_allowed(rules, path)[0]

    def test_comodines_y_fin_de_ruta(self):
        self.assertFalse(self.allowed("*", "/listado?filter=caro"))
        self.assertTrue(self.allowed("*", "/listado?page=2"))
        self.assertFalse(self.allowed("*", "/docs/a.pdf"))
        self.assertTrue(self.allowed("*", "/docs/a.pdf?x=1"), "$ ancla el final: con query ya no encaja")

    def test_gana_la_regla_mas_larga_y_en_empate_allow(self):
        self.assertFalse(self.allowed("*", "/private/x"))
        self.assertTrue(self.allowed("*", "/private/public/x"))
        rules = [(False, "/a"), (True, "/a")]
        self.assertTrue(recon.is_allowed(rules, "/a/b")[0])

    def test_grupo_propio_sustituye_al_de_todos(self):
        self.assertTrue(self.allowed("TestBot", "/private"), "Con grupo propio no aplican las reglas de *")
        self.assertFalse(self.allowed("testbot", "/only-for-testbot/x"), "Sin distinguir mayúsculas")
        self.assertFalse(self.allowed("OtherBot", "/only-for-testbot"), "Varios User-agent seguidos comparten grupo")

    def test_crawl_delay_y_sitemaps(self):
        _, delay, own = recon.rules_for(self.groups, "NadieBot")
        self.assertEqual(delay, 5)
        self.assertFalse(own)
        self.assertEqual(self.sitemaps, ["https://example.com/sitemap.xml"])

    def test_robots_txt_siempre_permitido(self):
        self.assertTrue(recon.is_allowed([(False, "/")], "/robots.txt")[0])

    def test_agentes_de_ia_excluidos(self):
        robots = recon.Robots(url="https://example.com/robots.txt", status=200, groups=self.groups, sitemaps=self.sitemaps)
        verdict = recon.robots_verdict(robots, "TestBot", "https://example.com/private/x")
        self.assertEqual(verdict["ai_agents_blocked"], ["GPTBot", "ClaudeBot"])
        self.assertTrue(verdict["allowed_for_bot"])
        self.assertFalse(verdict["allowed_for_all"])

    def test_sin_robots_o_sin_respuesta(self):
        missing = recon.Robots(url="u", status=404)
        self.assertEqual(missing.mode, "unavailable")
        self.assertTrue(recon.robots_verdict(missing, "TestBot", "https://e.com/x")["allowed_for_bot"])
        down = recon.Robots(url="u", status=503)
        self.assertEqual(down.mode, "unreachable")
        self.assertFalse(recon.robots_verdict(down, "TestBot", "https://e.com/x")["allowed_for_bot"])
        network = recon.Robots(url="u", status=None, error="DNS")
        self.assertEqual(network.mode, "unreachable")


class ProtectionTests(unittest.TestCase):
    def detect(self, resp):
        parser = recon.parse_html(resp.text)
        return recon.detect_protection(resp, parser, len(parser.visible_text))

    def test_desafio_de_cloudflare(self):
        page = "<html><head><title>Just a moment...</title></head><body><script>window._cf_chl_opt={cvId:'3'}</script></body></html>"
        result = self.detect(response("https://e.com/", 403, page, headers={"cf-ray": "abc", "server": "cloudflare"}))
        self.assertTrue(result["blocked"])
        self.assertIn("Cloudflare", result["reason"])

    def test_cloudflare_que_deja_pasar_no_es_un_bloqueo(self):
        page = f"<html><head><title>Tienda</title><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script></head><body><p>{LONG_TEXT}</p></body></html>"
        result = self.detect(response("https://e.com/", 200, page, headers={"cf-ray": "abc", "server": "cloudflare"}, cookies=["__cf_bm"]))
        self.assertFalse(result["blocked"])
        self.assertEqual(result["vendors"], ["Cloudflare"])

    def test_captcha_de_datadome(self):
        page = "<html><body><iframe src='https://geo.captcha-delivery.com/captcha/?initialCid=x'></iframe></body></html>"
        result = self.detect(response("https://e.com/", 403, page, headers={"x-datadome": "protected"}, cookies=["datadome"]))
        self.assertTrue(result["blocked"])
        self.assertIn("DataDome", result["reason"])

    def test_tag_de_datadome_en_pagina_buena(self):
        page = f"<html><body><script src='https://js.datadome.co/tags.js'></script><p>{LONG_TEXT}</p></body></html>"
        result = self.detect(response("https://e.com/", 200, page))
        self.assertFalse(result["blocked"])
        self.assertIn("DataDome", result["vendors"])

    def test_akamai_access_denied(self):
        page = ("<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD><BODY><H1>Access Denied</H1>You don't have permission. "
                "<P>Reference&#32;&#35;18&#46;6b2d1102&#46;1700000000&#46;1a2b3c<P>https&#58;&#47;&#47;errors&#46;edgesuite&#46;net</BODY></HTML>")
        result = self.detect(response("https://e.com/", 403, page, headers={"server": "AkamaiGHost"}))
        self.assertTrue(result["blocked"])

    def test_429_es_un_no_y_apunta_los_limites(self):
        result = self.detect(response("https://e.com/api", 429, '{"error":"slow down"}', "application/json", headers={"retry-after": "60"}))
        self.assertTrue(result["blocked"])
        self.assertIn("retry-after", result["reason"])

    def test_recaptcha_en_un_formulario_no_bloquea(self):
        page = f"<html><body><p>{LONG_TEXT}</p><form><div class='g-recaptcha'></div></form></body></html>"
        result = self.detect(response("https://e.com/", 200, page))
        self.assertFalse(result["blocked"])
        self.assertEqual(result["captcha_widgets"], ["reCAPTCHA"])


class ParserTests(unittest.TestCase):
    def test_head_sin_cerrar_no_borra_el_texto(self):
        parser = recon.parse_html("<html><head><title>T</title><meta charset='utf-8'><body><p>Hola mundo con texto</p></body>")
        self.assertIn("Hola mundo", parser.visible_text)
        self.assertEqual(parser.title, "T")

    def test_script_autocerrado_no_se_come_el_resto(self):
        parser = recon.parse_html("<html><body><script src='a.js'/><p>Texto visible</p><a href='/x'/>Más texto</body></html>")
        self.assertIn("Texto visible", parser.visible_text)
        self.assertIn("Más texto", parser.visible_text)

    def test_noscript_y_estilos_no_cuentan(self):
        parser = recon.parse_html("<body><noscript>Activa JavaScript</noscript><style>.a{color:red}</style><p>Sí</p></body>")
        self.assertEqual(parser.visible_text, "Sí")
        self.assertIn("Activa JavaScript", " ".join(parser.noscript_parts))

    def test_bloques_repetidos(self):
        cards = "".join(f"<article class='product_pod card'><h3>Libro {i}</h3><p class='price'>£{i}.99</p></article>" for i in range(20))
        parser = recon.parse_html(f"<body><section>{cards}</section></body>")
        blocks = recon.repeated_blocks(parser)
        self.assertEqual(blocks[0]["selector"], "article.product_pod.card")
        self.assertEqual(blocks[0]["count"], 20)
        self.assertIn("Libro 0", blocks[0]["sample"])


class RealWorldRegressionTests(unittest.TestCase):
    """Lo que salió al probarlo contra webs reales (27/11/2026)."""

    def test_shopify_por_cabecera_y_por_marcas_tardias(self):
        late = "<html><body>" + ("<div class='x'>relleno</div>" * 40000) + "<script src='https://cdn.shopify.com/s.js'></script></body></html>"
        self.assertGreater(len(late), 800_000)
        found = recon.detect_platforms(response("https://shop.com/", 200, late), late)
        self.assertIn("Shopify", [item["name"] for item in found])
        by_header = recon.detect_platforms(response("https://shop.com/", 200, "<html></html>", headers={"powered-by": "Shopify"}), "<html></html>")
        self.assertEqual([item["name"] for item in by_header], ["Shopify"])
        by_generator = recon.detect_platforms(response("https://b.com/", 200, "<html></html>"), "<html></html>", generator="WordPress 6.6")
        self.assertEqual([item["name"] for item in by_generator], ["WordPress"])

    def test_un_icono_repetido_no_es_una_tarjeta(self):
        stars = "".join("<i class='icon-star'></i>" for _ in range(5))
        cards = "".join(f"<li class='col'><article class='product_pod'><a href='/b/{i}'>Libro {i}</a><p class='price_color'>£{i}.00</p>{stars}</article></li>" for i in range(20))
        blocks = recon.repeated_blocks(recon.parse_html(f"<body><ol class='row'>{cards}</ol><p>fin</p></body>"))
        selectors = [block["selector"] for block in blocks]
        self.assertNotIn("i.icon-star", selectors)
        self.assertIn(selectors[0], ("li.col", "article.product_pod"))
        self.assertEqual(blocks[0]["sample"], "Libro 0 £0.00", "Solo el texto de dentro de la primera tarjeta")
        price = next(block for block in blocks if block["selector"] == "p.price_color")
        self.assertFalse(price["has_link"])

    def test_una_barra_de_enlaces_no_gana_a_las_tarjetas(self):
        genres = "".join(f"<li class='genreList__genre'><a href='/g/{i}'>Love</a></li>" for i in range(60))
        quotes = "".join(f"<div class='quote'><span class='text'>“Una cita bastante larga número {i}, con su texto completo y su autor.”</span>"
                         f"<a href='/author/{i}'>Autor {i}</a></div>" for i in range(30))
        blocks = recon.repeated_blocks(recon.parse_html(f"<body><ul>{genres}</ul><section>{quotes}</section></body>"))
        self.assertEqual(blocks[0]["selector"], "div.quote")

    def test_esqueletos_de_carga_no_son_tarjetas(self):
        skeleton = "".join("<div class='animate-pulse bg-outline'>\u200c \u200c \u200c</div>" for _ in range(40))
        cards = "".join(f"<article class='card'><a href='/p/{i}'>Piso {i} en Madrid, 3 habitaciones, 250.000 €</a></article>" for i in range(10))
        blocks = recon.repeated_blocks(recon.parse_html(f"<body>{skeleton}{cards}</body>"))
        self.assertEqual(blocks[0]["selector"], "article.card")
        self.assertNotIn("div.animate-pulse.bg-outline", [block["selector"] for block in blocks])

    def test_globales_de_analitica_no_se_avisan(self):
        html = ("<script>window.TriplePixelData={TripleName:'x'};window.__TREKKIE_SHIM_QUEUE = window.__TREKKIE_SHIM_QUEUE || [];"
                "window.__filterStickyInit = true;window.__APP_STATE__ = {notJson: 1};</script>")
        _, notes = recon.embedded_state(recon.parse_html(html))
        self.assertEqual(len(notes), 1)
        self.assertIn("__APP_STATE__", notes[0])


class DataTests(unittest.TestCase):
    def test_estado_incrustado(self):
        state = {"props": {"pageProps": {"items": [{"id": i, "title": f"T{i}", "price": i * 10, "photos": [{"url": "a"}, {"url": "b"}, {"url": "c"}]} for i in range(12)]}}}
        html = (
            f"<html><body><script id='__NEXT_DATA__' type='application/json'>{json.dumps(state)}</script>"
            "<script>window.__INITIAL_STATE__ = {\"search\": {\"total\": 120, \"page\": 1}};"
            "window.dataLayer = window.dataLayer || [];"
            "window.__INITIAL_PROPS__ = JSON.parse(\"{\\\"a\\\": [1, 2]}\");"
            "window.__APP_STATE__ = {notJson: true};"
            "self.__next_f = self.__next_f || [];</script></body></html>"
        )
        parser = recon.parse_html(html)
        blobs, notes = recon.embedded_state(parser)
        names = [blob["name"] for blob in blobs]
        self.assertEqual(names, ["__NEXT_DATA__", "window.__INITIAL_STATE__", "window.__INITIAL_PROPS__"])
        self.assertTrue(any("__APP_STATE__" in note for note in notes))
        self.assertFalse(any(note.startswith(("window.dataLayer", "window.__next_f")) for note in notes))
        arrays = recon.top_item_arrays(blobs[0]["data"])
        self.assertEqual(arrays[0]["path"], "$.props.pageProps.items")
        self.assertEqual(arrays[0]["count"], 12)
        self.assertFalse(any(item["path"].startswith("$.props.pageProps.items[") for item in arrays), "Las fotos de cada anuncio no son otra lista")

    def test_json_ld_con_graph_y_item_list(self):
        products = [{"@type": "ListItem", "position": i, "item": {"@type": "Product", "name": f"P{i}", "offers": {"@type": "Offer", "price": "9.99", "priceCurrency": "EUR"}}} for i in range(5)]
        html = ("<script type='application/ld+json'>" + json.dumps({"@context": "https://schema.org", "@graph": [
            {"@type": "WebSite", "name": "x"}, {"@type": "Organization", "name": "Shop"},
            {"@type": "ItemList", "itemListElement": products}]}) + "</script>")
        blocks, errors = recon.jsonld_blocks(recon.parse_html(html))
        self.assertEqual(errors, 0)
        entities = {entity["type"]: entity for entity in recon.jsonld_entities(blocks)}
        self.assertEqual(entities["Product"]["count"], 5)
        self.assertEqual(entities["Product"]["properties"]["offers.price"], "9.99")
        self.assertNotIn("WebSite", entities)

    def test_feed_rss_y_atom(self):
        rss = "<?xml version='1.0'?><rss><channel><item><title>A</title><link>https://e.com/a</link><pubDate>Mon, 01 Jan 2024 00:00:00 GMT</pubDate></item><item><title>B</title></item></channel></rss>"
        info = recon.analyze_xml(rss)
        self.assertEqual((info["kind"], info["items"]), ("rss", 2))
        self.assertIn("pubDate", info["fields"])
        atom = "<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>A</title></entry></feed>"
        self.assertEqual(recon.analyze_xml(atom)["kind"], "atom")

    def test_ats(self):
        found = recon.detect_ats("https://www.acme.com/careers", "<a href='https://boards.greenhouse.io/acme'>Jobs</a> <a href='https://jobs.lever.co/acme-inc'>x</a>")
        self.assertEqual([(item["name"], item["slug"]) for item in found], [("Greenhouse", "acme"), ("Lever", "acme-inc")])
        self.assertEqual(found[0]["api"], "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true")


class VerdictTests(unittest.TestCase):
    ROBOTS_OK = response("https://e.com/robots.txt", 200, "User-agent: *\nDisallow: /private\nSitemap: https://e.com/sitemap.xml\n", "text/plain")
    SITEMAP = response("https://e.com/sitemap.xml", 200, "<?xml version='1.0'?><urlset><url><loc>https://e.com/a</loc></url><url><loc>https://e.com/b</loc></url></urlset>", "application/xml")

    def pages(self, **extra):
        return {"https://e.com/robots.txt": self.ROBOTS_OK, "https://e.com/sitemap.xml": self.SITEMAP, **extra}

    def test_disallowed_no_pide_la_pagina(self):
        result, client, _ = run(self.pages(), "https://e.com/private/list")
        self.assertEqual(result["verdict"], "disallowed")
        self.assertNotIn("https://e.com/private/list", client.calls)

    def test_check_disallowed_la_pide_pero_sigue_fuera(self):
        page = response("https://e.com/private/list", 200, f"<html><body><p>{LONG_TEXT}</p></body></html>")
        result, client, _ = run(self.pages(**{"https://e.com/private/list": page}), "https://e.com/private/list", check_disallowed=True)
        self.assertEqual(result["verdict"], "disallowed")
        self.assertIn("Si se decide usarla igualmente", result["summary"])
        self.assertIn("https://e.com/private/list", client.calls)

    def test_estructurada(self):
        html = "<html><body><script type='application/ld+json'>" + json.dumps([{"@type": "Product", "name": f"P{i}"} for i in range(3)]) + "</script></body></html>"
        result, _, out = run(self.pages(**{"https://e.com/p": response("https://e.com/p", 200, html)}), "https://e.com/p")
        self.assertEqual(result["verdict"], "structured")
        self.assertEqual(result["sitemap"]["count"], 2)
        self.assertTrue(os.path.exists(os.path.join(result["folder"], "jsonld.json")))

    def test_html_de_servidor(self):
        result, _, _ = run(self.pages(**{"https://e.com/h": response("https://e.com/h", 200, f"<html><body><p>{LONG_TEXT}</p></body></html>")}), "https://e.com/h")
        self.assertEqual(result["verdict"], "html")

    def test_aplicacion_que_pinta_el_navegador(self):
        html = "<html><body><div id='root'></div><noscript>You need to enable JavaScript to run this app.</noscript><script src='/app.js'></script></body></html>"
        result, _, _ = run(self.pages(**{"https://e.com/spa": response("https://e.com/spa", 200, html)}), "https://e.com/spa")
        self.assertEqual(result["verdict"], "js")

    def test_bloqueada(self):
        page = response("https://e.com/b", 403, "<html><head><title>Access Denied</title></head><body>no</body></html>")
        result, _, _ = run(self.pages(**{"https://e.com/b": page}), "https://e.com/b")
        self.assertEqual(result["verdict"], "blocked")

    def test_muro_de_login(self):
        page = response("https://e.com/jobs", 200, "<html><body><form><input type='password'></form></body></html>", final_url="https://e.com/login?next=/jobs")
        result, _, _ = run(self.pages(**{"https://e.com/jobs": page}), "https://e.com/jobs")
        self.assertEqual(result["verdict"], "login")

    def test_api_json(self):
        body = json.dumps({"data": [{"id": i, "name": f"n{i}", "price": i} for i in range(25)], "meta": {"total": 250, "next_cursor": "abc"}})
        result, _, _ = run(self.pages(**{"https://e.com/api/items": response("https://e.com/api/items", 200, body, "application/json")}), "https://e.com/api/items")
        self.assertEqual(result["verdict"], "api")
        self.assertEqual(result["data"]["item_arrays"][0]["path"], "$.data")
        self.assertIn("$.meta.next_cursor = abc", result["data"]["pagination"])

    def test_api_o_feed_miran_la_portada_para_las_condiciones(self):
        body = json.dumps({"data": [{"id": i, "name": f"n{i}"} for i in range(5)]})
        home = response("https://e.com/", 200, f"<html><body><p>{LONG_TEXT}</p><a href='/legal/terms'>Términos y condiciones</a>"
                        "<a href='/developers'>API para desarrolladores</a></body></html>")
        pages = self.pages(**{"https://e.com/api/items": response("https://e.com/api/items", 200, body, "application/json"), "https://e.com/": home})
        result, client, _ = run(pages, "https://e.com/api/items")
        links = [link["url"] for link in result["data"]["homepage"]["legal_links"]]
        self.assertIn("https://e.com/legal/terms", links)
        self.assertIn("https://e.com/developers", links)
        self.assertEqual(client.calls.count("https://e.com/"), 1)

    def test_feed_con_ids_repetidos_y_ttl(self):
        rss = ("<?xml version='1.0'?><rss><channel><ttl>60</ttl>"
               "<item><title>A</title><guid>g1</guid></item><item><title>B</title><guid>g1</guid></item><item><title>C</title><guid>g2</guid></item>"
               "</channel></rss>")
        result, _, _ = run(self.pages(**{"https://e.com/feed": response("https://e.com/feed", 200, rss, "application/rss+xml")}), "https://e.com/feed")
        self.assertEqual(result["data"]["xml"]["duplicate_ids"], 1)
        self.assertTrue(any("repiten el id" in note for note in result["notes"]))
        self.assertTrue(any("cada 60 min" in note for note in result["notes"]))

    def test_feed_aunque_diga_text_html(self):
        rss = "<?xml version='1.0'?><rss><channel><item><title>A</title></item></channel></rss>"
        result, _, _ = run(self.pages(**{"https://e.com/feed": response("https://e.com/feed", 200, rss, "text/html")}), "https://e.com/feed")
        self.assertEqual(result["verdict"], "feed")

    def test_xhtml_no_es_un_feed(self):
        page = response("https://e.com/x", 200, f"<html xmlns='http://www.w3.org/1999/xhtml'><body><p>{LONG_TEXT}</p></body></html>", "application/xhtml+xml")
        result, _, _ = run(self.pages(**{"https://e.com/x": page}), "https://e.com/x")
        self.assertEqual(result["verdict"], "html")

    def test_robots_que_no_responde_no_oculta_el_diagnostico(self):
        pages = {"https://e.com/robots.txt": response("https://e.com/robots.txt", 503, "down", "text/plain"),
                 "https://e.com/h": response("https://e.com/h", 200, f"<html><body><p>{LONG_TEXT}</p></body></html>")}
        result, _, _ = run(pages, "https://e.com/h")
        self.assertEqual(result["verdict"], "html")
        self.assertTrue(any("RFC 9309" in note for note in result["notes"]))

    def test_informe_markdown(self):
        results = [run(self.pages(), "https://e.com/private/x")[0],
                   run(self.pages(**{"https://e.com/h": response("https://e.com/h", 200, f"<html><body><p>{LONG_TEXT}</p></body></html>")}), "https://e.com/h")[0]]
        out = tempfile.mkdtemp()
        path = os.path.join(out, "report.md")
        recon.write_markdown(results, path, SimpleNamespace(user_agent="TestBot/1.0"))
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("| 1 | https://e.com/private/x | ⛔ robots.txt no lo permite", text)
        self.assertIn("✅ HTML de servidor", text)


if __name__ == "__main__":
    unittest.main()
