"""Tareas de Celery del motor."""

from celery import shared_task

from catalog import ingest

from . import crawl


@shared_task(name="scraper.crawl_source")
def crawl_source_task(run_id: int) -> None:
    """Hace un rastreo que ya está en cola."""
    if crawl.is_paused():  # Sigue en cola: crawl_all lo vuelve a lanzar cuando se reanude
        return
    crawl.execute_run(run_id)


@shared_task(name="scraper.crawl_all")
def crawl_all() -> int:
    """Lanza las fuentes a las que les toca y recoge los rastreos que se quedaron colgados."""
    return len(crawl.crawl_all())


@shared_task(name="scraper.expire_stale")
def expire_stale() -> int:
    """Retira lo que ninguna fuente ha vuelto a enseñar."""
    return ingest.expire_stale()
