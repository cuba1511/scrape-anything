"""Lecturas del catálogo. Las páginas y la API llaman a lo mismo: lo que se ve y lo que recibe un programa no pueden divergir."""

from django.core.cache import cache
from django.db.models import Count, Prefetch, Q

from . import schema
from .filters import ItemFilters
from .models import Appearance, Item

PAGE_SIZE = 24


def search_items(filters: ItemFilters):
    listed = Appearance.objects.filter(is_listed=True).select_related("source").order_by("price", "first_seen_at")
    queryset = Item.objects.annotate(sources_count=Count("appearances", filter=Q(appearances__is_listed=True), distinct=True))
    return filters.apply(queryset).prefetch_related(Prefetch("appearances", queryset=listed, to_attr="listed_appearances"))


def item_payload(item: Item, detail: bool = False) -> dict:
    """Un elemento como datos simples: lo mismo para la plantilla y para la API."""
    appearances = getattr(item, "listed_appearances", None)
    if appearances is None:
        appearances = list(item.appearances.filter(is_listed=True).select_related("source").order_by("price", "first_seen_at"))
    data = {
        "id": item.pk,
        "title": item.title,
        "url": item.url,
        "image_url": item.image_url,
        "price": str(item.price) if item.price is not None else None,
        "currency": item.currency,
        "location": item.location,
        "category": item.category,
        "tags": item.tags,
        "attributes": item.attributes,
        "published_at": item.published_at.isoformat() if item.has_published_date else None,  # None: ninguna fuente lo dice
        "first_seen_at": item.first_seen_at.isoformat() if item.first_seen_at else None,
        "last_seen_at": item.last_seen_at.isoformat() if item.last_seen_at else None,
        "is_active": item.is_active,
        "sources": [{"slug": appearance.source.slug, "name": appearance.source.name, "url": appearance.url,
                     "price": str(appearance.price) if appearance.price is not None else None, "currency": appearance.currency,
                     "last_seen_at": appearance.last_seen_at.isoformat()} for appearance in appearances],
    }
    if detail:
        data["description_text"] = item.description_text
    return data


def attribute_rows(item: Item) -> list:
    """Los campos propios de un elemento, en el orden del esquema y con su etiqueta y unidad, para la ficha."""
    rows = []
    for spec in schema.FIELDS:
        value = (item.attributes or {}).get(spec.key)
        if value in (None, "", []):
            continue
        if isinstance(value, bool):
            value = "Sí" if value else "No"
        elif isinstance(value, list):
            value = ", ".join(str(part) for part in value)
        rows.append({"key": spec.key, "label": spec.label, "value": f"{value} {spec.unit}".strip() if spec.unit else value})
    return rows


def card_attributes(item: Item) -> list:
    return [row for row in attribute_rows(item) if schema.FIELDS_BY_KEY[row["key"]].in_card]


def filter_options() -> dict:
    """Lo que se ofrece en los filtros: fuentes, categorías y los valores de cada campo `choice`. Diez minutos en caché."""
    cached = cache.get("catalog:filter-options")
    if cached is not None:
        return cached
    from scraper.models import Source

    active = Item.objects.filter(is_active=True)
    options = {
        "sources": list(Source.objects.filter(appearances__is_listed=True).distinct().order_by("name").values("slug", "name")),
        "categories": sorted({value for value in active.exclude(category="").values_list("category", flat=True).distinct()[:300]}),
        "choices": {},
    }
    for spec in schema.FIELDS:
        if spec.filter == "choice":
            values = active.values_list(f"attributes__{spec.key}", flat=True).distinct()[:300]
            options["choices"][spec.key] = sorted({str(value) for value in values if value not in (None, "")})
    cache.set("catalog:filter-options", options, 600)
    return options
