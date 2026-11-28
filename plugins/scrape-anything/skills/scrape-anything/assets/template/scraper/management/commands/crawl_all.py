"""Lo que hace el programador cada 15 minutos: lanzar las fuentes a las que les toca. Para desplegar con cron en vez de Celery beat
(con CELERY_EAGER=true los rastreos se hacen en el acto, en este proceso)."""

from django.core.management.base import BaseCommand

from scraper import crawl


class Command(BaseCommand):
    help = "Lanza las fuentes a las que les toca (como el programador)."

    def handle(self, *args, **options):
        sent = crawl.crawl_all()
        self.stdout.write(f"{len(sent)} rastreo(s) lanzados" if sent else "Nada que lanzar (¿CRAWL_ENABLED=true? ¿en pausa? ¿no toca aún?)")
