"""El catálogo. Un elemento (`Item`) es único aunque salga en varias fuentes; cada aparición en una fuente es un `Appearance`.

    Source ──< Appearance >── Item      lo mismo en dos fuentes («__SA_ITEM__») es un Item con dos Appearance

Lo común a cualquier agregador son columnas; lo propio de este dominio va en `Item.attributes`, según catalog/schema.py.
"""

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone


class Item(models.Model):
    """Un elemento del catálogo («__SA_ITEM__»), único. Lo de aquí es lo mejor que sabemos entre todas sus apariciones (catalog.ingest.merge)."""

    fingerprint = models.CharField(max_length=40, unique=True, help_text="Lo que hace que dos apariciones sean el mismo (schema.dedup_key).")
    title = models.CharField("título", max_length=300)
    url = models.URLField("enlace", max_length=1000)
    description_html = models.TextField("descripción (HTML saneado)", blank=True)
    description_text = models.TextField("descripción", blank=True)
    image_url = models.URLField("imagen", max_length=1000, blank=True)
    price = models.DecimalField("precio", max_digits=14, decimal_places=2, null=True, blank=True, help_text="El más bajo entre sus fuentes, en `currency`.")
    currency = models.CharField("moneda", max_length=8, blank=True)
    location = models.CharField("ubicación", max_length=200, blank=True)
    category = models.CharField("categoría", max_length=120, blank=True, db_index=True)
    tags = models.JSONField("etiquetas", default=list, blank=True)
    attributes = models.JSONField("atributos", default=dict, blank=True, encoder=DjangoJSONEncoder, help_text="Los campos de catalog/schema.py.")
    published_at = models.DateTimeField("publicado", db_index=True)
    first_seen_at = models.DateTimeField("visto por primera vez", default=timezone.now)
    last_seen_at = models.DateTimeField("visto por última vez", default=timezone.now, db_index=True)
    expires_at = models.DateTimeField("caduca", null=True, blank=True)
    is_active = models.BooleanField("activo", default=True)
    search_text = models.TextField(blank=True, help_text="Texto normalizado en el que se busca.")

    class Meta:
        verbose_name = "__SA_ITEM__"
        verbose_name_plural = "__SA_ITEMS__"
        ordering = ["-published_at", "-id"]
        indexes = [
            models.Index(fields=["is_active", "-published_at"], name="item_active_published"),
            models.Index(fields=["is_active", "price"], name="item_active_price"),
        ]

    def __str__(self):
        return self.title

    @property
    def has_published_date(self) -> bool:
        """¿Alguna fuente ha dicho cuándo se publicó? Si no, `published_at` es cuándo lo vimos por primera vez."""
        return bool(self.published_at and self.first_seen_at and self.published_at != self.first_seen_at)


class Appearance(models.Model):
    """Una aparición de un elemento en una fuente. `raw` guarda lo que dio la fuente: se puede volver a leer sin pedirlo."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="appearances")
    source = models.ForeignKey("scraper.Source", on_delete=models.CASCADE, related_name="appearances")
    external_id = models.CharField(max_length=200)
    url = models.URLField("enlace", max_length=1000)
    title = models.CharField("título", max_length=300)
    price = models.DecimalField("precio", max_digits=14, decimal_places=2, null=True, blank=True)
    currency = models.CharField("moneda", max_length=8, blank=True)
    signature = models.CharField(max_length=200, blank=True, help_text="Lo que dice el listado (p. ej. el precio): si cambia, se vuelve a pedir la ficha.")
    is_listed = models.BooleanField("sigue publicado", default=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    raw = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)

    class Meta:
        verbose_name = "aparición"
        verbose_name_plural = "apariciones"
        ordering = ["first_seen_at", "id"]
        constraints = [models.UniqueConstraint(fields=["source", "external_id"], name="appearance_unique_per_source")]

    def __str__(self):
        return f"{self.source}: {self.title}"
