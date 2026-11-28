"""Cuándo y cómo se rastrea una fuente. La fila de ScrapeRun existe desde que se pide: es la cola y es el historial.

    run, created = request_run(source, trigger)   # comprueba que se pueda y deja la fila en cola
    dispatch(run)                                 # la manda al worker (Celery)
    execute_run(run.pk)                           # lo hace el worker o `manage.py scrape`: rastrea, guarda y cierra la fila

Se respeta siempre el intervalo mínimo de la fuente, venga la petición del panel, de la programación o de la línea de comandos.
Solo `--force`, a mano, se lo salta.

Dos formas de recorrer una fuente por páginas:
- Rastreo periódico: pasa de página mientras haya elementos que no teníamos, hasta el `max_pages` de la fuente.
- Carga completa (`manage.py backfill`, trigger «backfill»): cada búsqueda hasta el final. Las fuentes con `backfill_every_days` la
  repiten solas, también la primera vez; si son exhaustivas y la carga llega entera al final, se retira lo suyo que ya no publican.

Con `details` (listado + ficha), lo ya guardado con la misma `signature` solo se marca como visto; lo nuevo o cambiado pide su ficha,
como mucho `details_per_run` por rastreo periódico (el resto lo recoge el siguiente).
"""

import hashlib
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, connection
from django.db.models import Q
from django.utils import timezone

from catalog import ingest
from catalog.models import Appearance
from catalog.signals import items_ingested

from .models import CrawlControl, ScrapeRun, Source
from .sources import SOURCES, SourceBlocked, SourceError, Walk

logger = logging.getLogger(__name__)

MAX_INVALID_RATIO = 0.5  # Si más de la mitad no se entiende, seguramente la fuente ha cambiado de formato
PROGRESS_EVERY = 100  # Cada tantos elementos la fila del rastreo dice por dónde va: así un rastreo largo no parece colgado
PARSE_ERRORS = (KeyError, TypeError, ValueError, AttributeError, IndexError)


class RunNotAllowed(Exception):
    """No se puede rastrear ahora, por el motivo del mensaje."""


# --- Interruptores ----------------------------------------------------------------------------------------------------------


def is_paused() -> bool:
    """¿Está todo el rastreo en pausa desde el panel?"""
    try:
        return CrawlControl.objects.filter(pk=1, paused=True).exists()
    except DatabaseError:  # Antes de migrar
        return False


def set_paused(paused: bool, by: str = "") -> None:
    control = CrawlControl.get()
    control.paused = paused
    control.changed_by = by[:120]
    control.save()


def is_automatic() -> bool:
    """¿Rastrea solo? Con CRAWL_ENABLED apagado o en pausa, el programador no lanza nada."""
    return settings.CRAWL_ENABLED and not is_paused()


def sync_sources() -> None:
    """Crea la fila de cada fuente declarada en código. Lo que se cambie después (activarla, apagarla) se respeta."""
    if Source._meta.db_table not in connection.introspection.table_names():
        return
    for slug, adapter in SOURCES.items():
        Source.objects.update_or_create(
            slug=slug, defaults={"name": adapter.name},
            create_defaults={"name": adapter.name, "enabled": adapter.default_enabled and slug not in settings.SCRAPER_EXCLUDED_SOURCES},
        )


# --- Pedir un rastreo -------------------------------------------------------------------------------------------------------


def next_allowed_at(source: Source):
    """Desde cuándo se puede volver a rastrear (None: ya)."""
    if source.last_run_at is None:
        return None
    return source.last_run_at + timedelta(hours=SOURCES[source.slug].min_interval_hours)


def backfill_due(source: Source, now=None) -> bool:
    """¿Le toca la carga completa? La primera vez y luego cada `backfill_every_days`: así se sabe qué sigue publicado."""
    adapter = SOURCES[source.slug]
    if not (adapter.backfill_every_days and adapter.backfill_max_pages):
        return False
    since = (now or timezone.now()) - timedelta(days=adapter.backfill_every_days)
    return not source.runs.filter(trigger=ScrapeRun.Trigger.BACKFILL, status=ScrapeRun.Status.SUCCESS, finished_at__gte=since).exists()


def trigger_for(source: Source, requested: str = ScrapeRun.Trigger.SCHEDULE) -> str:
    """La carga completa si le toca; si no, lo pedido."""
    return ScrapeRun.Trigger.BACKFILL if backfill_due(source) else requested


def request_run(source: Source, trigger: str, requested_by: str = "", force: bool = False) -> tuple:
    """Deja un rastreo en cola. Devuelve `(run, creado)`; si ya había uno en marcha, ese. Lanza RunNotAllowed si no se puede."""
    adapter = SOURCES.get(source.slug)
    if adapter is None:
        raise RunNotAllowed(f"{source.slug} ya no está en el código (scraper/sources/).")
    if adapter.kind == "manual":
        raise RunNotAllowed(f"{adapter.name} no se rastrea: sus datos se añaden a mano.")
    if source.slug in settings.SCRAPER_EXCLUDED_SOURCES:
        raise RunNotAllowed(f"{adapter.name} no se usa en este despliegue (SCRAPER_EXCLUDED_SOURCES).")
    if not source.enabled:
        raise RunNotAllowed(f"{adapter.name} está apagada.")
    if not adapter.is_configured():
        raise RunNotAllowed(f"{adapter.name} no está configurada. {adapter.setup_hint}".strip())
    if trigger == ScrapeRun.Trigger.BACKFILL and not adapter.backfill_max_pages:
        reason = "da todo su listado en cada rastreo" if not adapter.paginated() else "no tiene backfill_max_pages"
        raise RunNotAllowed(f"{adapter.name} no admite carga completa: {reason}.")
    if not force and is_paused():
        raise RunNotAllowed("El rastreo está en pausa desde el panel: reanúdalo antes de lanzar nada.")
    if source.is_paused and not force:
        raise RunNotAllowed(f"{adapter.name} está en pausa hasta {timezone.localtime(source.paused_until):%d/%m %H:%M}: {source.pause_reason}")
    active = source.runs.filter(status__in=ScrapeRun.ACTIVE).first()
    if active:
        return active, False
    allowed = next_allowed_at(source)
    if not force and allowed and allowed > timezone.now():
        raise RunNotAllowed(
            f"{adapter.name} se rastreó hace poco: puede volver a rastrearse a partir de las {timezone.localtime(allowed):%H:%M del %d/%m} "
            f"(como mínimo cada {adapter.min_interval_hours} h)."
        )
    return ScrapeRun.objects.create(source=source, trigger=trigger, requested_by=requested_by[:120]), True


def dispatch(run: ScrapeRun) -> bool:
    """Manda el rastreo al worker. Si la cola no responde, la fila sigue «en cola» y crawl_all la reintenta."""
    from .tasks import crawl_source_task

    try:
        crawl_source_task.delay(run.pk)
    except Exception:
        logger.warning("No se ha podido encolar el rastreo %s (¿está Redis levantado?)", run.pk, exc_info=True)
        return False
    return True


# --- Hacer el rastreo --------------------------------------------------------------------------------------------------------


def execute_run(run_id: int, http=None, browser=None, max_pages: int | None = None) -> ScrapeRun:
    """Hace el rastreo. Solo una vez: si otro worker ya lo ha cogido, no hace nada."""
    now = timezone.now()
    claimed = ScrapeRun.objects.filter(pk=run_id, status=ScrapeRun.Status.QUEUED).update(status=ScrapeRun.Status.RUNNING, started_at=now, progress_at=now)
    run = ScrapeRun.objects.select_related("source").get(pk=run_id)
    if not claimed:
        logger.info("El rastreo %s ya no está en cola (%s)", run_id, run.status)
        return run

    source = run.source
    Source.objects.filter(pk=source.pk).update(last_run_at=now)
    adapter = SOURCES[source.slug](http=http, browser=browser)
    backfill = run.trigger == ScrapeRun.Trigger.BACKFILL
    adapter.walk = walk_for(source, adapter, backfill, max_pages)
    stats = ingest.IngestStats()
    status, error = _crawl(run, source, adapter, stats, backfill)
    closed = 0
    if backfill and status == ScrapeRun.Status.SUCCESS and adapter.walk.complete and adapter.is_exhaustive and not stats.deferred:
        closed = ingest.close_unlisted(source, since=now)
        if closed < 0:
            status, error, closed = ScrapeRun.Status.PARTIAL, "La carga completa ha visto demasiado poco de lo que había: no se ha retirado nada.", 0

    run.status = status
    run.error = error[:2000]
    run.finished_at = run.progress_at = timezone.now()
    run.requests_made = adapter.requests_made
    _copy_stats(run, stats)
    run.details = {
        "pages": adapter.walk.pages,
        "complete": adapter.walk.complete,
        "closed": closed,
        "repeated": stats.repeated,
        "joined": stats.joined,
        "same_source": stats.same_source,
        "same_source_samples": stats.same_source_samples,
        "deferred": stats.deferred,
        "bytes": getattr(adapter.http, "bytes_received", 0),
        "out_of_scope_samples": stats.out_of_scope_samples,
        "invalid_samples": stats.invalid_samples,
        "unknown_fields": stats.unknown_fields,
    }
    run.save()

    if status == ScrapeRun.Status.BLOCKED:
        pause_source(source, error)
    elif status in (ScrapeRun.Status.SUCCESS, ScrapeRun.Status.PARTIAL):
        Source.objects.filter(pk=source.pk).update(last_success_at=timezone.now(), paused_until=None, pause_reason="")
    if stats.created or stats.updated or closed:
        items_ingested.send_robust(sender=execute_run, source=source, run=run, created=stats.created, updated=stats.updated, closed=closed)
    logger.info("Rastreo de %s (%s): %s. %s leídos, %s nuevos, %s actualizados, %s sin cambios, %s fuera de ámbito, %s no válidos, "
                "%s retirados, %s peticiones", source.slug, run.trigger, status, stats.fetched, stats.created, stats.updated,
                stats.unchanged, stats.out_of_scope, stats.invalid, closed, run.requests_made)
    return run


def walk_for(source: Source, adapter, backfill: bool, max_pages: int | None = None) -> Walk:
    """Hasta dónde se recorre cada búsqueda: la carga completa, hasta el final; el resto, hasta lo que ya teníamos."""
    if backfill:
        return Walk(max_pages=max_pages or adapter.backfill_max_pages)

    def known(ids: list) -> int:
        return Appearance.objects.filter(source=source, external_id__in=ids).count()

    return Walk(max_pages=max_pages or adapter.max_pages, known=known)


def _crawl(run: ScrapeRun, source: Source, adapter, stats: ingest.IngestStats, backfill: bool) -> tuple:
    """(estado, error). Lo que ya se ha guardado se queda aunque la fuente falle a mitad."""
    stored = set()  # Lo ya visto en este rastreo: una fuente puede dar lo mismo en varias búsquedas
    unchanged = []
    details_left = None if (backfill or not adapter.details) else adapter.details_per_run
    try:
        try:
            for payload in adapter.fetch():
                stats.fetched += 1
                if stats.fetched % PROGRESS_EVERY == 0:
                    ingest.touch(source, unchanged)
                    unchanged.clear()
                    _save_progress(run, adapter, stats)
                digest = _digest(payload)
                if digest in stored:
                    stats.repeated += 1
                    continue
                stored.add(digest)
                signature = _signature(adapter, payload)
                if adapter.details:
                    external_id = adapter.item_id(payload)
                    if external_id and Appearance.objects.filter(source=source, external_id=external_id, signature=signature).exists():
                        unchanged.append(external_id)
                        stats.unchanged += 1
                        continue
                    if details_left is not None and details_left <= 0:
                        stats.deferred += 1
                        adapter.walk.complete = False
                        break  # Las fichas que faltan las pide el siguiente rastreo: no hace falta seguir pasando páginas
                    try:
                        payload = adapter.fetch_details(payload)
                    except SourceBlocked:
                        raise
                    except SourceError as exc:  # Una ficha que falla (retirada entre el listado y la ficha) no para el rastreo
                        stats.invalid += 1
                        stats.sample_invalid(f"{external_id or 'sin id'}: ficha: {exc}"[:200])
                        continue
                    if details_left is not None:
                        details_left -= 1
                try:
                    ingest.ingest(source, adapter.parse(payload), stats, payload, signature=signature)
                except PARSE_ERRORS as exc:
                    stats.invalid += 1
                    stats.sample_invalid(f"{type(exc).__name__}: {exc}"[:200])
        finally:
            ingest.touch(source, unchanged)
            adapter.close()
    except SourceBlocked as exc:
        return ScrapeRun.Status.BLOCKED, str(exc)
    except SourceError as exc:
        return (ScrapeRun.Status.PARTIAL if stats.fetched else ScrapeRun.Status.FAILED), str(exc)
    except Exception as exc:
        logger.exception("Error inesperado rastreando %s", source.slug)
        return ScrapeRun.Status.FAILED, f"Error inesperado: {type(exc).__name__}: {exc}"[:500]
    if stats.fetched and stats.invalid / stats.fetched > MAX_INVALID_RATIO:
        return ScrapeRun.Status.PARTIAL, f"{stats.invalid} de {stats.fetched} no se han entendido: ¿ha cambiado el formato de la fuente?"
    if stats.unknown_fields:
        logger.warning("%s da atributos que no están en catalog/schema.py (no se guardan): %s", source.slug, ", ".join(stats.unknown_fields))
    return ScrapeRun.Status.SUCCESS, ""


def _signature(adapter, payload) -> str:
    try:
        return str(adapter.signature(payload) or "")[:200]
    except PARSE_ERRORS:
        return ""


def _digest(payload) -> bytes:
    """El mismo elemento, idéntico: si cambia algo, se guarda otra vez."""
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).digest()


def _copy_stats(run: ScrapeRun, stats: ingest.IngestStats) -> None:
    run.fetched = stats.fetched
    run.created_items = stats.created
    run.updated_items = stats.updated
    run.unchanged_items = stats.unchanged
    run.out_of_scope = stats.out_of_scope
    run.invalid = stats.invalid


def _save_progress(run: ScrapeRun, adapter, stats: ingest.IngestStats) -> None:
    ScrapeRun.objects.filter(pk=run.pk).update(
        progress_at=timezone.now(), requests_made=adapter.requests_made, fetched=stats.fetched, created_items=stats.created,
        updated_items=stats.updated, unchanged_items=stats.unchanged, out_of_scope=stats.out_of_scope, invalid=stats.invalid,
    )
    logger.info("%s: %s leídos, %s nuevos, %s páginas", run.source.slug, stats.fetched, stats.created, adapter.walk.pages)


def pause_source(source: Source, reason: str) -> None:
    """La fuente nos ha dicho que no: no se le pide nada más durante un tiempo, lo pida quien lo pida (salvo --force)."""
    Source.objects.filter(pk=source.pk).update(paused_until=timezone.now() + timedelta(hours=settings.SCRAPER_BLOCK_PAUSE_HOURS),
                                               pause_reason=reason[:300])


# --- Programación ------------------------------------------------------------------------------------------------------------


def crawl_all() -> list:
    """Lo que hace la tarea periódica: recoger lo que se quedó colgado y lanzar lo que toque. Devuelve los rastreos enviados."""
    now = timezone.now()
    recover_stale(now)
    if not settings.CRAWL_ENABLED:
        logger.info("Rastreo desactivado (CRAWL_ENABLED=false): no se lanza nada")
        return []
    if is_paused():
        logger.info("Rastreo en pausa desde el panel: no se lanza nada")
        return []
    sync_sources()
    sent = []
    # En cola desde hace rato: se perdieron (Redis caído, worker reiniciado). Mandarlos dos veces es inocuo (execute_run los coge una vez)
    for run in ScrapeRun.objects.filter(status=ScrapeRun.Status.QUEUED, queued_at__lt=now - timedelta(minutes=5)):
        if dispatch(run):
            sent.append(run.pk)
    # Solo las que siguen en el código: una fuente retirada deja su fila, y no puede tumbar la pasada de las demás
    for source in Source.objects.filter(enabled=True, slug__in=list(SOURCES)).exclude(slug__in=settings.SCRAPER_EXCLUDED_SOURCES):
        try:
            run, created = request_run(source, trigger_for(source), "programación")
        except RunNotAllowed:
            continue
        if created and dispatch(run):
            sent.append(run.pk)
    return sent


def recover_stale(now=None) -> int:
    """Un rastreo «en curso» que lleva horas sin avanzar murió con su worker: se cierra para no bloquear la fuente."""
    now = now or timezone.now()
    limit = now - timedelta(hours=settings.SCRAPER_RUN_STALE_HOURS)
    stalled = Q(progress_at__lt=limit) | Q(progress_at__isnull=True, started_at__lt=limit)
    return ScrapeRun.objects.filter(stalled, status=ScrapeRun.Status.RUNNING).update(
        status=ScrapeRun.Status.FAILED, finished_at=now, error="El worker se detuvo a mitad de este rastreo."
    )


# --- Sin guardar y volver a leer ----------------------------------------------------------------------------------------------


def dry_run(slug: str, limit: int = 5, details: bool = True, http=None, browser=None, max_pages: int = 1):
    """Lo que daría la fuente, sin tocar la BD: [(payload, RawItem o error)]. Para probar una fuente contra la web real."""
    adapter = SOURCES[slug](http=http, browser=browser)
    adapter.walk = Walk(max_pages=max_pages)
    results = []
    try:
        for payload in adapter.fetch():
            if adapter.details and details:
                payload = adapter.fetch_details(payload)
            try:
                results.append((payload, adapter.parse(payload)))
            except PARSE_ERRORS as exc:
                results.append((payload, exc))
            if len(results) >= limit:
                break
    finally:
        adapter.close()
    return results, adapter


def reparse(slug: str | None = None) -> ingest.IngestStats:
    """Vuelve a leer lo guardado (`Appearance.raw`) con el código y el esquema de ahora, sin pedir nada a las fuentes. Mantiene cómo
    están agrupados y cuándo se vio cada uno."""
    stats = ingest.IngestStats()
    appearances = Appearance.objects.select_related("source").order_by("id")
    if slug:
        appearances = appearances.filter(source__slug=slug)
    adapters: dict = {}
    for appearance in appearances.iterator():
        adapter_class = SOURCES.get(appearance.source.slug)
        if adapter_class is None:
            continue
        adapter = adapters.setdefault(appearance.source.slug, adapter_class())  # parse no toca la red
        stats.fetched += 1
        try:
            raw = adapter.parse(appearance.raw)
        except PARSE_ERRORS as exc:
            stats.invalid += 1
            stats.sample_invalid(f"{appearance.source.slug}:{appearance.external_id}: {type(exc).__name__}: {exc}"[:200])
            continue
        ingest.ingest(appearance.source, raw, stats, appearance.raw, now=appearance.last_seen_at, signature=appearance.signature, touch_seen=False)
    return stats
