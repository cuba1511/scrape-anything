from django.core.management.base import BaseCommand

from catalog import ingest


class Command(BaseCommand):
    help = "Retira lo que ninguna fuente enseña desde hace ITEMS_STALE_AFTER_DAYS o ya ha caducado."

    def handle(self, *args, **options):
        self.stdout.write(f"{ingest.expire_stale()} retirados")
