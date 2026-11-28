"""Lo que enseña el panel del motor (/panel/), como datos simples: cada fuente, su salud, los últimos rastreos y los totales.

Avisa también de lo que falla sin error: una fuente que responde bien pero ya no da nada suele ser una página que ha cambiado.
"""

from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from catalog.models import Appearance, Item

from . import crawl
from .models import ScrapeRun, Source
from .sources import SOURCES

HEALTH_RUNS = 3


def source_rows(now=None) -> list:
    now = now or timezone.now()
    crawl.sync_sources()
    rows = []
    sources = {source.slug: source for source in Source.objects.all()}
    counts = dict(Appearance.objects.filter(is_listed=True, item__is_active=True).values("source__slug").annotate(n=Count("id")).values_list("source__slug", "n"))
    for slug, adapter in SOURCES.items():
        source = sources.get(slug)
        if source is None:
            continue
        runs = list(source.runs.order_by("-queued_at")[:6])
        last = runs[0] if runs else None
        allowed = crawl.next_allowed_at(source)
        rows.append({
            "slug": slug,
            "name": adapter.name,
            "homepage": adapter.homepage,
            "kind": adapter.kind,
            "access_note": adapter.access_note,
            "enabled": source.enabled,
            "configured": adapter.is_configured(),
            "setup_hint": adapter.setup_hint,
            "excluded": slug in settings.SCRAPER_EXCLUDED_SOURCES,
            "paused_until": source.paused_until if source.is_paused else None,
            "pause_reason": source.pause_reason if source.is_paused else "",
            "interval_hours": adapter.min_interval_hours,
            "backfill": bool(adapter.backfill_max_pages),
            "next_allowed_at": allowed if allowed and allowed > now else None,
            "last_run": last,
            "last_success_at": source.last_success_at,
            "active_items": counts.get(slug, 0),
            "warnings": warnings(source, adapter, runs, now),
        })
    return rows


def warnings(source, adapter, runs: list, now) -> list:
    found = []
    if source.is_paused:
        found.append(f"En pausa hasta {timezone.localtime(source.paused_until):%d/%m %H:%M}: {source.pause_reason}")
    finished = [run for run in runs if run.status not in ScrapeRun.ACTIVE]
    if len(finished) >= HEALTH_RUNS and all(run.status in (ScrapeRun.Status.FAILED, ScrapeRun.Status.BLOCKED) for run in finished[:HEALTH_RUNS]):
        found.append(f"Los últimos {HEALTH_RUNS} rastreos han fallado: {finished[0].error[:160]}")
    ok = [run for run in finished if run.status in (ScrapeRun.Status.SUCCESS, ScrapeRun.Status.PARTIAL)]
    if len(ok) >= 3 and all(run.fetched == 0 for run in ok[:2]) and any(run.fetched for run in ok[2:]):
        found.append("Responde, pero los dos últimos rastreos no han dado nada (antes sí): ¿ha cambiado la página?")
    if finished and finished[0].status == ScrapeRun.Status.PARTIAL and finished[0].error:
        found.append(f"Último rastreo incompleto: {finished[0].error[:160]}")
    if finished and (finished[0].details or {}).get("same_source"):
        found.append(f"{finished[0].details['same_source']} elementos distintos de esta fuente se han juntado entre sí: ¿dedup_key demasiado floja?")
    if finished and (finished[0].details or {}).get("unknown_fields"):
        found.append("Da campos que no están en catalog/schema.py: " + ", ".join(finished[0].details["unknown_fields"][:8]))
    if source.enabled and source.last_success_at and source.last_success_at < now - timedelta(hours=adapter.min_interval_hours * 4 + 24):
        found.append(f"Sin un rastreo correcto desde el {timezone.localtime(source.last_success_at):%d/%m %H:%M}")
    return found


def recent_runs(limit: int = 30) -> list:
    return list(ScrapeRun.objects.select_related("source").order_by("-queued_at")[:limit])


def totals() -> dict:
    items = Item.objects.aggregate(
        active=Count("id", filter=Q(is_active=True)),
        total=Count("id"),
    )
    multi = Item.objects.filter(is_active=True).annotate(n=Count("appearances", filter=Q(appearances__is_listed=True))).filter(n__gte=2).count()
    return {**items, "multi_source": multi, "appearances": Appearance.objects.filter(is_listed=True).count()}


def engine_status() -> dict:
    last_schedule = ScrapeRun.objects.filter(trigger=ScrapeRun.Trigger.SCHEDULE).order_by("-queued_at").values_list("queued_at", flat=True).first()
    return {
        "crawl_enabled": settings.CRAWL_ENABLED,
        "paused": crawl.is_paused(),
        "eager": settings.CELERY_TASK_ALWAYS_EAGER,
        "last_scheduled_run": last_schedule,
        "user_agent": settings.SCRAPER_USER_AGENT,
    }


def public_sources() -> list:
    """Lo que se enseña de las fuentes sin cuenta (/api/sources): de dónde salen los datos y si están al día."""
    rows = []
    for row in source_rows():
        if not row["enabled"] or row["excluded"]:
            continue
        rows.append({"slug": row["slug"], "name": row["name"], "homepage": row["homepage"], "active_items": row["active_items"],
                     "last_success_at": row["last_success_at"].isoformat() if row["last_success_at"] else None})
    return rows
