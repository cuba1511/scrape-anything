"""Vuelve a leer lo guardado con el código y el esquema de ahora, sin pedir nada a las fuentes.

    python manage.py reparse [demo]       # tras cambiar parse() o catalog/schema.py: mantiene cómo está agrupado
    python manage.py reparse --rebuild    # tras cambiar dedup_key: borra el catálogo y lo rehace desde lo guardado (pide confirmación)
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog import ingest
from catalog.models import Appearance, Item
from scraper import crawl
from scraper.models import Source
from scraper.sources import SOURCES


class Command(BaseCommand):
    help = "Vuelve a leer lo guardado (Appearance.raw) sin pedir nada a las fuentes."

    def add_arguments(self, parser):
        parser.add_argument("slug", nargs="?")
        parser.add_argument("--rebuild", action="store_true", help="Rehace el catálogo entero (vuelve a agrupar los duplicados)")
        parser.add_argument("--yes", action="store_true", help="Sin pedir confirmación")

    def handle(self, *args, slug, rebuild, yes, **options):
        if slug and slug not in SOURCES:
            raise CommandError(f"No existe la fuente {slug}")
        if not rebuild:
            stats = crawl.reparse(slug)
            self._report(stats)
            return
        if slug:
            raise CommandError("--rebuild rehace el catálogo entero: no admite una fuente")
        if not yes and input("Se borra el catálogo y se rehace desde lo guardado. ¿Seguir? [s/N] ").strip().lower() not in ("s", "si", "sí", "y", "yes"):
            self.stdout.write("Nada cambiado.")
            return
        rows = list(Appearance.objects.values("source_id", "raw", "signature", "first_seen_at", "last_seen_at", "is_listed").order_by("first_seen_at", "id"))
        sources = {source.pk: source for source in Source.objects.all()}
        stats = ingest.IngestStats()
        with transaction.atomic():
            Item.objects.all().delete()
            adapters = {}
            for row in rows:
                source = sources[row["source_id"]]
                if source.slug not in SOURCES:
                    continue
                adapter = adapters.setdefault(source.slug, SOURCES[source.slug]())
                stats.fetched += 1
                try:
                    raw = adapter.parse(row["raw"])
                except crawl.PARSE_ERRORS as exc:
                    stats.invalid += 1
                    stats.sample_invalid(f"{source.slug}: {type(exc).__name__}: {exc}"[:200])
                    continue
                item = ingest.ingest(source, raw, stats, row["raw"], now=row["last_seen_at"], signature=row["signature"])
                if item is not None:
                    Appearance.objects.filter(source=source, external_id=raw.external_id).update(first_seen_at=row["first_seen_at"], is_listed=row["is_listed"])
        self._report(stats)

    def _report(self, stats):
        self.stdout.write(f"{stats.fetched} leídos · {stats.created} nuevos · {stats.updated} actualizados · {stats.out_of_scope} fuera de ámbito · {stats.invalid} no válidos")
        for sample in stats.invalid_samples[:5]:
            self.stdout.write(f"  no válido: {sample}")
        if stats.unknown_fields:
            self.stdout.write(self.style.WARNING(f"  campos que no están en catalog/schema.py: {', '.join(stats.unknown_fields)}"))
