"""Guarda una respuesta real de una fuente para sus tests, sin datos de contacto.

    python manage.py capture_page demo https://books.toscrape.com/catalogue/page-1.html catalogue-page-1.html
    python manage.py capture_page mifuente "https://api.mifuente.com/items?page=1" items-page-1.json --redact authorName
    python manage.py capture_page spa https://spa.com/listado listado.html --browser      # pintada con JavaScript
    python manage.py capture_page feed https://e.com/feed.rss feed.xml --from-file recon/03-e.com-feed-rss/response.xml

Va a scraper/tests/fixtures/<fuente>/<nombre> (con gzip si pasa de 200 KB). Pide con las mismas reglas que el rastreo (User-Agent
propio, un «no» es un no). Cambia emails y teléfonos por valores ficticios y vacía las claves de `--redact`; los nombres de personas
no se detectan solos: revisa las claves que lista antes de subir la página. Una petición por página.
"""

from django.core.management.base import BaseCommand, CommandError

from scraper.capture import anonymize, contact_keys, save_fixture
from scraper.sources import SOURCES, SourceError
from scraper.sources.base import SourceHttp


class Command(BaseCommand):
    help = "Guarda una respuesta real (anonimizada) en scraper/tests/fixtures/<fuente>/ para sus tests."

    def add_arguments(self, parser):
        parser.add_argument("slug", help="La fuente (su carpeta de fixtures); puede no estar registrada aún")
        parser.add_argument("url")
        parser.add_argument("name", help="Nombre del fichero: items-page-1.json, detail-1234.html...")
        parser.add_argument("--browser", action="store_true", help="Pintada con JavaScript (Playwright)")
        parser.add_argument("--from-file", help="No pedir nada: usar una respuesta ya bajada (p. ej. recon/<carpeta>/response.html)")
        parser.add_argument("--redact", action="append", default=[], help="Clave de JSON o atributo que se vacía (repetible)")

    def handle(self, *args, slug, url, name, browser, redact, from_file, **options):
        adapter = SOURCES.get(slug)
        try:
            if from_file:
                with open(from_file, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            elif browser:
                from scraper.sources.browser import BrowserClient

                client = BrowserClient(delay=0)
                try:
                    text = client.get_html(url)
                finally:
                    client.close()
            else:
                http = adapter(http=None).http if adapter else SourceHttp(delay=0)
                text = http.get_text(url)
        except (SourceError, OSError) as exc:
            raise CommandError(f"No se pudo guardar {url}: {exc}") from exc
        text, counts = anonymize(text, redact)
        path = save_fixture(slug, name, text)
        self.stdout.write(self.style.SUCCESS(f"Guardada en {path} ({len(text.encode()) // 1024} KB)"))
        if path.endswith(".gz") and not name.endswith(".gz"):
            self.stdout.write(f"  Pasa de 200 KB y se ha comprimido: en `pages` del test pon «{name}.gz»")
        for label, count in counts.items():
            if count:
                self.stdout.write(f"  {count} {label} anonimizados")
        for key in redact:
            if not counts.get(f"clave {key}"):
                self.stdout.write(self.style.WARNING(f"  --redact {key} no ha cambiado nada: la clave no está o su valor no es un texto (vacía las claves de dentro)"))
        if keys := contact_keys(text):
            self.stdout.write(self.style.WARNING("Revisa estas claves: si llevan datos de un particular, vacíalas con --redact; el nombre de "
                                                 "una empresa, una agencia o un personaje público puede quedarse: " + ", ".join(keys)))
