from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sync_sources(sender, **kwargs):
    from .crawl import sync_sources

    sync_sources()


class ScraperConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "scraper"
    verbose_name = "Motor"

    def ready(self):
        # Las fuentes se declaran en código (scraper/sources/); su fila en la BD se crea al migrar y antes de cada pasada del programador
        post_migrate.connect(_sync_sources, sender=self)
