from datetime import datetime, timezone
from decimal import Decimal

from django.test import SimpleTestCase

from catalog import normalize


class NumberTests(SimpleTestCase):
    def test_numeros_escritos_de_todas_formas(self):
        cases = {"1.250": "1250", "1,250": "1250", "1.250,50": "1250.50", "1,250.50": "1250.50", "51.77": "51.77", "12 500": "12500",
                 "1.250.000 €": "1250000", "S/ 1,250,000.50": "1250000.50", "€ 12": "12", "-5,5": "-5.5", "3 habitaciones": "3"}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(normalize.parse_number(text), Decimal(expected))

    def test_separador_decimal_explicito(self):
        self.assertEqual(normalize.parse_number("1.250", decimal="."), Decimal("1.250"))
        self.assertEqual(normalize.parse_number("1,5", decimal=","), Decimal("1.5"))

    def test_lo_que_no_es_un_numero(self):
        for value in (None, "", "abc", True, "1.2.3,4,5"):
            with self.subTest(value=value):
                self.assertIsNone(normalize.parse_number(value))

    def test_importes_con_moneda(self):
        self.assertEqual(normalize.parse_money("£51.77"), (Decimal("51.77"), "GBP"))
        self.assertEqual(normalize.parse_money("1.250.000 €"), (Decimal("1250000"), "EUR"))
        self.assertEqual(normalize.parse_money("S/ 350,000"), (Decimal("350000"), "PEN"))
        self.assertEqual(normalize.parse_money("USD 1,200"), (Decimal("1200"), "USD"))
        self.assertEqual(normalize.parse_money("Consultar", default_currency="EUR"), (None, "EUR"))


class TextTests(SimpleTestCase):
    def test_limpiar_y_plegar(self):
        self.assertEqual(normalize.clean_text("  <b>Hola</b>&nbsp;&amp;   adiós "), "Hola & adiós")
        self.assertEqual(normalize.fold("Ingeniería de DATOS"), "ingenieria de datos")
        self.assertEqual(normalize.key_text("Acme, S.L."), "acme s l")

    def test_enlaces(self):
        self.assertEqual(normalize.safe_url(" https://e.com/a b"), "")
        self.assertEqual(normalize.safe_url("//cdn.e.com/x.jpg"), "https://cdn.e.com/x.jpg")
        self.assertEqual(normalize.safe_url("javascript:alert(1)"), "")
        self.assertEqual(normalize.safe_url("https://e.com/x?y=1"), "https://e.com/x?y=1")

    def test_html_de_terceros_saneado(self):
        dirty = '<p onclick="x()">Hola <script>alert(1)</script><a href="javascript:x()">a</a><a href="https://e.com">b</a></p>'
        clean = normalize.sanitize_html(dirty)
        self.assertNotIn("script", clean)
        self.assertNotIn("onclick", clean)
        self.assertNotIn("javascript:", clean)
        self.assertIn('rel="nofollow noopener noreferrer"', clean)

    def test_fechas(self):
        self.assertEqual(normalize.to_datetime("2024-01-02T10:00:00Z"), datetime(2024, 1, 2, 10, tzinfo=timezone.utc))
        self.assertEqual(normalize.to_datetime("Mon, 01 Jan 2024 10:00:00 GMT"), datetime(2024, 1, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(normalize.to_datetime(1704103200000), datetime(2024, 1, 1, 10, tzinfo=timezone.utc))
        self.assertEqual(normalize.to_datetime("2024-01-02").tzinfo, timezone.utc)
        self.assertIsNone(normalize.to_datetime("ayer"))

    def test_booleanos(self):
        self.assertEqual([normalize.to_bool(value) for value in ("Sí", "no", "1", 0, "quizá")], [True, False, True, False, None])
