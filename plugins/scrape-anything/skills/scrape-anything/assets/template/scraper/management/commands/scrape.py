"""Rastrea fuentes en el acto, sin worker (el mismo camino que el programador: ScrapeRun, intervalo y pausas).

    python manage.py scrape demo                    # rastreo periódico, respetando el intervalo de la fuente
    python manage.py scrape demo --force            # aunque no toque (solo a mano)
    python manage.py scrape demo --dry-run          # lo que daría, sin guardar nada (5 elementos; --limit N)
    python manage.py scrape --all                   # todas las activas a las que les toca
    python manage.py scrape demo --backfill         # carga completa (como `manage.py backfill`)
"""

import json
from dataclasses import asdict

from django.core.management.base import BaseCommand, CommandError

from scraper import crawl
from scraper.models import ScrapeRun, Source
from scraper.sources import SOURCES


class Command(BaseCommand):
    help = "Rastrea fuentes en el acto (sin worker). --dry-run enseña lo que daría sin guardar nada."

    def add_arguments(self, parser):
        parser.add_argument("slugs", nargs="*", help=f"Fuentes: {', '.join(sorted(SOURCES)) or '(ninguna)'}")
        parser.add_argument("--all", action="store_true", dest="all_sources", help="Todas las fuentes activas")
        parser.add_argument("--force", action="store_true", help="Aunque no toque por su intervalo o esté en pausa")
        parser.add_argument("--backfill", action="store_true", help="Carga completa: cada búsqueda hasta el final")
        parser.add_argument("--max-pages", type=int, help="Tope de páginas por búsqueda en este rastreo")
        parser.add_argument("--dry-run", action="store_true", help="No guarda nada: enseña los elementos que daría")
        parser.add_argument("--limit", type=int, default=5, help="Con --dry-run, cuántos elementos (por defecto 5)")
        parser.add_argument("--no-details", action="store_true", help="Con --dry-run, sin pedir la ficha de cada uno")
        parser.add_argument("--json", action="store_true", dest="as_json", help="Con --dry-run, el payload y el RawItem completos en JSON")

    def handle(self, *args, slugs, all_sources, force, backfill, max_pages, dry_run, limit, no_details, as_json, **options):
        unknown = [slug for slug in slugs if slug not in SOURCES]
        if unknown:
            raise CommandError(f"No existen: {', '.join(unknown)}. Fuentes: {', '.join(sorted(SOURCES))}")
        if dry_run:
            for slug in slugs or sorted(SOURCES):
                self._dry_run(slug, limit, not no_details, max_pages or 1, as_json)
            return
        crawl.sync_sources()
        sources = Source.objects.filter(enabled=True, slug__in=list(SOURCES)) if all_sources else Source.objects.filter(slug__in=slugs)
        if not sources:
            raise CommandError("Dime qué fuentes (o --all).")
        for source in sources:
            requested = ScrapeRun.Trigger.BACKFILL if backfill else ScrapeRun.Trigger.CLI
            try:
                run, created = crawl.request_run(source, requested if backfill else crawl.trigger_for(source, requested), "línea de comandos", force=force)
            except crawl.RunNotAllowed as exc:
                self.stdout.write(self.style.WARNING(f"{source.slug}: {exc}"))
                continue
            if not created:
                self.stdout.write(self.style.WARNING(f"{source.slug}: ya había un rastreo en marcha ({run.pk}, {run.status})"))
                continue
            self.stdout.write(f"{source.slug}: rastreando ({run.get_trigger_display().lower()})...")
            run = crawl.execute_run(run.pk, max_pages=max_pages)
            style = self.style.SUCCESS if run.status == ScrapeRun.Status.SUCCESS else self.style.WARNING
            self.stdout.write(style(
                f"{source.slug}: {run.get_status_display()} · {run.fetched} leídos · {run.created_items} nuevos · {run.updated_items} "
                f"actualizados ({(run.details or {}).get('joined', 0)} juntados con lo de otra fuente) · {run.unchanged_items} sin cambios · "
                f"{run.out_of_scope} fuera de ámbito · {run.invalid} no válidos · {run.requests_made} peticiones"
                + (f"\n  {run.error}" if run.error else "")))
            for sample in (run.details or {}).get("invalid_samples", [])[:5]:
                self.stdout.write(f"  no válido: {sample}")
            if (run.details or {}).get("same_source"):
                self.stdout.write(self.style.WARNING(
                    f"  {run.details['same_source']} elementos distintos de esta misma fuente se han juntado entre sí por dedup_key: si no son "
                    f"lo mismo, la clave es demasiado floja (catalog/schema.py). Ejemplos: {'; '.join(run.details.get('same_source_samples', [])[:3])}"))
            if (run.details or {}).get("unknown_fields"):
                self.stdout.write(self.style.WARNING(f"  campos que no están en catalog/schema.py: {', '.join(run.details['unknown_fields'])}"))

    def _dry_run(self, slug: str, limit: int, details: bool, max_pages: int, as_json: bool) -> None:
        self.stdout.write(self.style.MIGRATE_HEADING(f"{slug} (sin guardar nada)"))
        try:
            results, adapter = crawl.dry_run(slug, limit=limit, details=details, max_pages=max_pages)
        except Exception as exc:
            raise CommandError(f"{slug}: {type(exc).__name__}: {exc}") from exc
        for payload, raw in results:
            if isinstance(raw, Exception):
                self.stdout.write(self.style.ERROR(f"  ✗ no se entiende: {type(raw).__name__}: {raw}"))
                if as_json:
                    self.stdout.write(_dumps(payload))
                continue
            data = asdict(raw)
            if as_json:
                self.stdout.write(_dumps({"payload": payload, "item": data}))
            else:
                extra = ", ".join(f"{key}={value}" for key, value in data["attributes"].items() if value not in (None, "", []))
                price = f" · {data['price']} {data['currency']}" if data["price"] not in (None, "") else ""
                common = " · ".join(part for part in (
                    data["location"] and f"lugar: {data['location'][:40]}", data["category"] and f"categoría: {data['category'][:40]}",
                    data["tags"] and f"etiquetas: {', '.join(map(str, data['tags'][:5]))}", data["published_at"] and f"publicado: {data['published_at']}",
                    data["image_url"] and "con imagen", data["description"] and f"descripción: {len(data['description'])} caracteres") if part)
                self.stdout.write(f"  ✓ [{data['external_id']}] {data['title'][:70]}{price}\n    {data['url']}" + (f"\n    {common}" if common else "")
                                  + (f"\n    {extra}" if extra else ""))
        self.stdout.write(f"  {len(results)} elementos · {adapter.requests_made} peticiones")


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)
