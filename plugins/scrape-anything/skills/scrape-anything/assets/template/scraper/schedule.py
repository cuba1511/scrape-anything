"""Tareas periódicas del motor (Celery beat). config/celery.py las carga sin importar Django.

El rastreo solo lanza algo con CRAWL_ENABLED=true. Cada fuente va a su ritmo (`min_interval_hours`): crawl_all solo mira a quién le toca.
"""

from celery.schedules import crontab

SCHEDULE = {
    # Lanza las fuentes a las que les toca y recoge los rastreos que se quedaron colgados
    "scraper.crawl_all": {"task": "scraper.crawl_all", "schedule": crontab(minute="*/15")},
    # Retira lo que ninguna fuente enseña desde hace ITEMS_STALE_AFTER_DAYS o ya ha caducado
    "scraper.expire_stale": {"task": "scraper.expire_stale", "schedule": crontab(hour=4, minute=20)},
}
