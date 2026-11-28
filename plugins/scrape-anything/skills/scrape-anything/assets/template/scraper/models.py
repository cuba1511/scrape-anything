"""El estado del motor. Cómo se rastrea cada fuente está en el código (scraper/sources/); aquí, lo que cambia en marcha.

    Source ──< ScrapeRun        de dónde salen los datos y cada rastreo, con sus números
    CrawlControl                el interruptor general (una sola fila): pausar todo el rastreo sin desplegar
"""

from django.db import models
from django.utils import timezone


class Source(models.Model):
    """Una fuente en la BD: se crea sola por cada clase de SOURCES (scraper.crawl.sync_sources). Activarla o apagarla se respeta."""

    slug = models.SlugField(max_length=40, unique=True)
    name = models.CharField("nombre", max_length=80)
    enabled = models.BooleanField("activa", default=True)
    paused_until = models.DateTimeField("en pausa hasta", null=True, blank=True)
    pause_reason = models.CharField("motivo de la pausa", max_length=300, blank=True)
    last_run_at = models.DateTimeField("último rastreo", null=True, blank=True)
    last_success_at = models.DateTimeField("último rastreo correcto", null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "fuente"

    def __str__(self):
        return self.name

    @property
    def is_paused(self) -> bool:
        return bool(self.paused_until and self.paused_until > timezone.now())


class ScrapeRun(models.Model):
    """Un rastreo de una fuente. La fila existe desde que se pide: es su sitio en la cola y su historial."""

    class Status(models.TextChoices):
        QUEUED = "queued", "En cola"
        RUNNING = "running", "En curso"
        SUCCESS = "success", "Correcto"
        PARTIAL = "partial", "Incompleto"
        FAILED = "failed", "Ha fallado"
        BLOCKED = "blocked", "Bloqueado por la fuente"

    ACTIVE = (Status.QUEUED, Status.RUNNING)

    class Trigger(models.TextChoices):
        SCHEDULE = "schedule", "Programado"
        WEB = "web", "Desde el panel"
        CLI = "cli", "Línea de comandos"
        BACKFILL = "backfill", "Carga completa"

    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name="runs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    trigger = models.CharField(max_length=10, choices=Trigger.choices)
    requested_by = models.CharField("pedido por", max_length=120, blank=True)
    queued_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    progress_at = models.DateTimeField("último avance", null=True, blank=True)  # Un rastreo largo no está colgado mientras avance
    finished_at = models.DateTimeField(null=True, blank=True)
    requests_made = models.PositiveIntegerField("peticiones", default=0)
    fetched = models.PositiveIntegerField("leídos", default=0)
    created_items = models.PositiveIntegerField("nuevos", default=0)
    updated_items = models.PositiveIntegerField("actualizados", default=0)
    unchanged_items = models.PositiveIntegerField("sin cambios", default=0)
    out_of_scope = models.PositiveIntegerField("fuera de ámbito", default=0)
    invalid = models.PositiveIntegerField("no válidos", default=0)
    error = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-queued_at", "-id"]
        verbose_name = "rastreo"
        indexes = [models.Index(fields=["source", "-queued_at"], name="scraperun_source_queued")]

    def __str__(self):
        return f"{self.source} {self.queued_at:%Y-%m-%d %H:%M} ({self.status})"

    @property
    def duration(self):
        if self.started_at and self.finished_at:
            return self.finished_at - self.started_at
        return None


class CrawlControl(models.Model):
    """El interruptor general del rastreo (una sola fila, pk=1). En pausa, el programador no lanza nada y lo encolado espera."""

    paused = models.BooleanField("en pausa", default=False)
    changed_at = models.DateTimeField(auto_now=True)
    changed_by = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "control del rastreo"
        verbose_name_plural = "control del rastreo"

    def __str__(self):
        return "Rastreo en pausa" if self.paused else "Rastreo activo"

    @classmethod
    def get(cls) -> "CrawlControl":
        control, _ = cls.objects.get_or_create(pk=1)
        return control
