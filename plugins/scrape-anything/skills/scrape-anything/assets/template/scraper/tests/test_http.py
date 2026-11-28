"""Las reglas comunes de SourceHttp: User-Agent propio, un «no» para y no se reintenta, solo se reintenta lo que es del servidor."""

import requests
from django.test import SimpleTestCase, override_settings

from scraper.sources import SourceBlocked, SourceError

from .fakes import fake_response, http


class SourceHttpTests(SimpleTestCase):
    @override_settings(SCRAPER_USER_AGENT="MiBot/1.0 (+https://mi.web/bot)")
    def test_se_identifica_y_no_se_hace_pasar_por_un_navegador(self):
        agent = http().session.headers["User-Agent"]
        self.assertEqual(agent, "MiBot/1.0 (+https://mi.web/bot)")
        self.assertNotIn("Mozilla", agent)

    def test_un_no_para_y_no_se_reintenta(self):
        for status in (401, 403, 407, 429, 451, 999):
            with self.subTest(status=status):
                client = http(fake_response(status))
                with self.assertRaises(SourceBlocked):
                    client.get_json("https://example.com/")
                self.assertEqual(client.requests_made, 1, "Ante un no no se insiste")

    def test_un_429_apunta_lo_que_dice_la_fuente_de_sus_limites(self):
        client = http(fake_response(429, headers={"Retry-After": "60", "X-RateLimit-Remaining": "0"}))
        with self.assertRaises(SourceBlocked) as caught:
            client.get_json("https://example.com/")
        self.assertIn("volver en 60 s", str(caught.exception))
        self.assertIn("quedan 0", str(caught.exception))

    def test_una_pagina_de_comprobacion_con_200_es_un_no(self):
        client = http(fake_response(200, text="<html><head><title>Just a moment...</title></head></html>"))
        with self.assertRaises(SourceBlocked):
            client.get_text("https://example.com/")

    def test_un_503_de_desafio_es_un_no_y_no_se_reintenta(self):
        client = http(fake_response(503, text="<html><script>window._cf_chl_opt={}</script></html>"))
        with self.assertRaises(SourceBlocked):
            client.get_text("https://example.com/")
        self.assertEqual(client.requests_made, 1)

    def test_cabecera_de_desafio(self):
        client = http(fake_response(403, text="", headers={"cf-mitigated": "challenge"}))
        with self.assertRaises(SourceBlocked):
            client.get_text("https://example.com/")

    def test_una_pagina_grande_con_un_script_de_antibots_no_es_un_bloqueo(self):
        page = "<html><head><title>Tienda</title><script src='https://geo.captcha-delivery.com/x.js'></script></head><body>" + "<p>texto</p>" * 20000 + "</body></html>"
        self.assertIn("texto", http(fake_response(200, text=page)).get_text("https://example.com/"))

    def test_una_redireccion_a_la_pagina_de_acceso_es_un_no(self):
        client = http(fake_response(200, text="<html></html>", url="https://example.com/login?next=/jobs"))
        with self.assertRaises(SourceBlocked):
            client.get_text("https://example.com/jobs")

    def test_errores_del_servidor_se_reintentan_y_acaban(self):
        client = http(fake_response(503), fake_response(500), fake_response(200, body={"ok": True}))
        self.assertEqual(client.get_json("https://example.com/"), {"ok": True})
        self.assertEqual(client.requests_made, 3)
        client = http(fake_response(503), fake_response(503), fake_response(503))
        with self.assertRaises(SourceError):
            client.get_json("https://example.com/")

    def test_fallo_de_red_se_reintenta(self):
        client = http(requests.ConnectionError("nada"), fake_response(200, body={"ok": True}))
        self.assertEqual(client.get_json("https://example.com/"), {"ok": True})

    def test_un_404_es_un_error_sin_reintentos(self):
        client = http(fake_response(404))
        with self.assertRaises(SourceError):
            client.get_text("https://example.com/")
        self.assertEqual(client.requests_made, 1)

    def test_json_con_saltos_de_linea_sin_escapar(self):
        client = http(fake_response(200, content=b'{"a": "linea\nlinea"}', content_type="application/json"))
        self.assertEqual(client.get_json("https://example.com/"), {"a": "linea\nlinea"})

    def test_respuesta_que_no_es_json(self):
        with self.assertRaises(SourceError):
            http(fake_response(200, text="<html>no</html>")).get_json("https://example.com/")

    def test_sin_charset_se_lee_con_su_codificacion_de_verdad(self):
        # Sin charset en la cabecera, requests supone ISO-8859-1 y «£» sale «Â£»
        page = '<html><head><meta charset="utf-8"></head><body>£51.77 · Ingeniería</body></html>'.encode("utf-8")
        text = http(fake_response(200, content=page, content_type="text/html")).get_text("https://example.com/")
        self.assertIn("£51.77 · Ingeniería", text)

    def test_pausa_entre_peticiones(self):
        waits = []
        from scraper.sources.base import SourceHttp

        from .fakes import FakeSession

        client = SourceHttp(delay=2, session=FakeSession(fake_response(200, body={}), fake_response(200, body={})), sleep=waits.append)
        client.get_json("https://example.com/1")
        client.get_json("https://example.com/2")
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 1.5)
