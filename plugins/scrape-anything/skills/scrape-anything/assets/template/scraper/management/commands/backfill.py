"""Carga completa de una fuente: cada búsqueda hasta el final (o hasta --max-pages). Mismo ritmo, mismas paradas ante un «no».

    python manage.py backfill demo [--max-pages 10] [--force]

Se puede repetir: lo guardado solo se actualiza. Si la fuente es exhaustiva y la carga llega entera, se retira lo suyo que ya no publica.
"""

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Carga completa de una fuente (cada búsqueda hasta el final)."

    def add_arguments(self, parser):
        parser.add_argument("slugs", nargs="+")
        parser.add_argument("--max-pages", type=int)
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, slugs, max_pages, force, **options):
        call_command("scrape", *slugs, backfill=True, max_pages=max_pages, force=force, stdout=self.stdout)
