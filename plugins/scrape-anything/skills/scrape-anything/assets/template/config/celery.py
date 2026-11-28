"""Cola de tareas. Worker y programador en local: `make worker`.

Las tareas periódicas están en scraper/schedule.py (sin importar Django), y aquí se cargan.
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("__SA_PROJECT_SLUG__")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

from scraper.schedule import SCHEDULE  # noqa: E402  (no importa Django)

app.conf.beat_schedule = SCHEDULE
