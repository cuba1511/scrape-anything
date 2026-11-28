"""De un RawItem a la BD: limpiar, normalizar según el esquema, reconocer duplicados y quedarse con lo mejor de cada fuente.

    ingest(source, raw, stats, payload)   lo que hace el rastreo con cada elemento
    touch(source, external_ids)           lo ya guardado que sigue igual: solo se marca como visto
    expire_stale()                        retira lo que ninguna fuente enseña desde hace tiempo (tarea diaria)
    close_unlisted(source, since)         tras una carga completa de una fuente exhaustiva: retira lo suyo que ya no publica
"""

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import normalize, schema
from .models import Appearance, Item

logger = logging.getLogger(__name__)

MAX_TAGS = 20
MAX_LIST = 30
MAX_SAMPLES = 25
MAX_CLOSE_RATIO = 0.3  # Una carga completa que dejaría sin ver más que esto de una fuente se ha cortado: no retira nada
SEARCHABLE_DESCRIPTION_CHARS = 6000


@dataclass
class NormalizedItem:
    """Un elemento ya limpio, listo para comparar y guardar. Es lo que reciben schema.dedup_key y schema.in_scope."""

    external_id: str
    url: str
    title: str
    description_html: str = ""
    description_text: str = ""
    image_url: str = ""
    price: Decimal | None = None
    currency: str = ""
    location: str = ""
    category: str = ""
    tags: list = field(default_factory=list)
    published_at: datetime | None = None
    expires_at: datetime | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class IngestStats:
    fetched: int = 0
    created: int = 0
    updated: int = 0  # Ya estaban en el catálogo (de esta fuente o de otra)
    joined: int = 0  # De esos, los que llegan por primera vez de esta fuente y se han juntado con lo de otra (duplicados juntados)
    same_source: int = 0  # Elementos distintos de esta misma fuente que dedup_key ha juntado entre sí: ¿clave demasiado floja?
    same_source_samples: list = field(default_factory=list)
    unchanged: int = 0  # Ya guardados y sin cambios en el listado: solo se marcan como vistos
    out_of_scope: int = 0
    invalid: int = 0
    repeated: int = 0  # Llegaron otra vez idénticos en el mismo rastreo
    deferred: int = 0  # Fichas que esperan al siguiente rastreo (tope de `details_per_run`)
    out_of_scope_samples: list = field(default_factory=list)
    invalid_samples: list = field(default_factory=list)
    unknown_fields: list = field(default_factory=list)  # Claves de `attributes` que no están en catalog/schema.py

    def sample_out_of_scope(self, value: str) -> None:
        if value not in self.out_of_scope_samples and len(self.out_of_scope_samples) < MAX_SAMPLES:
            self.out_of_scope_samples.append(value)

    def sample_invalid(self, value: str) -> None:
        if len(self.invalid_samples) < MAX_SAMPLES:
            self.invalid_samples.append(value)


# --- Normalizar ----------------------------------------------------------------------------------------------------------


def normalize_item(raw, now=None) -> NormalizedItem:
    """RawItem → NormalizedItem. Lanza ValueError si le falta lo imprescindible (id, enlace http(s) o título)."""
    now = now or timezone.now()
    external_id = str(raw.external_id or "").strip()[:200]
    url = normalize.safe_url(raw.url)
    title = normalize.clean_text(raw.title)[:300]
    missing = [name for name, value in (("id", external_id), ("enlace válido", url), ("título", title)) if not value]
    if missing:
        raise ValueError("falta " + ", ".join(missing))
    description = raw.description or ""
    if normalize.looks_like_html(description):
        description_html = normalize.sanitize_html(description)
        description_text = normalize.html_to_text(description_html)
    else:
        description_html = ""
        description_text = normalize.clean_text(description)
    price = normalize.to_decimal(raw.price)
    if price is not None and (price < 0 or price >= Decimal("1e12")):
        price = None
    published_at = normalize.to_datetime(raw.published_at)
    if published_at and published_at > now:  # Una fecha futura (husos, errores de la fuente) se deja en ahora
        published_at = now
    tags = normalize.unique(normalize.clean_text(tag)[:60] for tag in normalize.to_list(raw.tags))
    attributes, _ = normalize_attributes(raw.attributes)
    return NormalizedItem(
        external_id=external_id,
        url=url,
        title=title,
        description_html=description_html,
        description_text=description_text,
        image_url=normalize.safe_url(raw.image_url),
        price=price.quantize(Decimal("0.01")) if price is not None else None,
        currency=normalize.clean_text(raw.currency).upper()[:8] if price is not None else "",
        location=normalize.clean_text(raw.location)[:200],
        category=normalize.clean_text(raw.category)[:120],
        tags=[tag for tag in tags if tag][:MAX_TAGS],
        published_at=published_at,
        expires_at=normalize.to_datetime(raw.expires_at),
        attributes=attributes,
    )


def normalize_attributes(values) -> tuple:
    """(atributos normalizados según schema.FIELDS, claves desconocidas). Los vacíos no se guardan.

    Se guardan como JSON comparable: números como números (los decimales, como float) y fechas en ISO, para que los filtros por
    rango funcionen igual en SQLite y en Postgres.
    """
    clean, unknown = {}, []
    for key, value in (values or {}).items():
        spec = schema.FIELDS_BY_KEY.get(key)
        if spec is None:
            unknown.append(key)
            continue
        value = normalize_value(spec.kind, value)
        if value not in (None, "", [], {}):
            clean[key] = value
    return clean, unknown


def normalize_value(kind: str, value):
    if kind == "int":
        return normalize.to_int(value)
    if kind == "decimal":
        return normalize.to_float(value)
    if kind == "bool":
        return normalize.to_bool(value)
    if kind == "date":
        moment = normalize.to_datetime(value)
        return moment.date().isoformat() if moment else None
    if kind == "datetime":
        moment = normalize.to_datetime(value)
        return moment.astimezone(dt_timezone.utc).isoformat() if moment else None
    if kind == "list":
        return normalize.unique(normalize.clean_text(item)[:120] for item in normalize.to_list(value) if normalize.clean_text(item))[:MAX_LIST]
    if kind == "url":
        return normalize.safe_url(value)
    return normalize.clean_text(value)[:500]


def fingerprint(source_slug: str, item: NormalizedItem) -> str:
    """La huella de lo que hace que dos apariciones sean el mismo elemento. Sin clave de deduplicación, la fuente y su id: no se
    junta con nada de otra fuente."""
    key = schema.dedup_key(item)
    base = f"k:{key}" if key else f"s:{source_slug}:{item.external_id}"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


# --- Guardar -------------------------------------------------------------------------------------------------------------


def ingest(source, raw, stats: IngestStats, payload: dict, now=None, signature: str = "", touch_seen: bool = True) -> Item | None:
    """Guarda un elemento. Devuelve el Item, o None si no es válido o queda fuera del ámbito.

    `touch_seen=False` (al volver a leer lo guardado, `reparse`) no lo da por visto ahora ni lo reactiva.
    """
    now = now or timezone.now()
    try:
        item = normalize_item(raw, now)
    except ValueError as exc:
        stats.invalid += 1
        stats.sample_invalid(f"{getattr(raw, 'external_id', '') or 'sin id'}: {exc}"[:200])
        return None
    _, unknown = normalize_attributes(raw.attributes)
    for key in unknown:
        if key not in stats.unknown_fields:
            stats.unknown_fields.append(key)
    accepted, reason = schema.in_scope(item)
    if not accepted:
        stats.out_of_scope += 1
        stats.sample_out_of_scope((reason or item.title)[:120])
        return None
    with transaction.atomic():
        stored, created, joined = _store(source, item, payload, now, signature, touch_seen)
    if created:
        stats.created += 1
    else:
        stats.updated += 1
        if joined == "other":
            stats.joined += 1
        elif joined == "same":
            stats.same_source += 1
            if len(stats.same_source_samples) < MAX_SAMPLES:
                stats.same_source_samples.append(f"{item.external_id} → {stored.title[:80]}")
    return stored


def _store(source, item: NormalizedItem, payload: dict, now, signature: str, touch_seen: bool) -> tuple:
    key = fingerprint(source.slug, item)
    appearance = Appearance.objects.select_related("item").select_for_update().filter(source=source, external_id=item.external_id).first()
    target = appearance.item if appearance else Item.objects.filter(fingerprint=key).first()
    created = target is None
    joined = ""  # "other": primera vez de esta aparición y el elemento ya venía de otra fuente · "same": de esta misma fuente
    if appearance is None and not created:
        joined = "other" if target.appearances.exclude(source=source).exists() else "same"
    if created:
        target = Item(fingerprint=key, title=item.title, url=item.url, published_at=item.published_at or now, first_seen_at=now,
                      last_seen_at=now)
        merge(target, item, now, touch_seen=True)
        try:
            with transaction.atomic():  # Otro worker puede haberlo creado a la vez desde otra fuente
                target.save()
        except IntegrityError:
            target = Item.objects.get(fingerprint=key)
            created = False
            joined = "other" if target.appearances.exclude(source=source).exists() else "same"
            merge(target, item, now, touch_seen)
            target.save()
    else:
        merge(target, item, now, touch_seen)
        target.save()

    fields = {"item": target, "url": item.url, "title": item.title, "price": item.price, "currency": item.currency,
              "signature": (signature or "")[:200], "raw": payload if isinstance(payload, dict) else {"payload": payload}}
    if touch_seen:
        fields.update(last_seen_at=now, is_listed=True)
    Appearance.objects.update_or_create(source=source, external_id=item.external_id, defaults=fields,
                                        create_defaults={**fields, "first_seen_at": now, "last_seen_at": now, "is_listed": True})
    refresh_price(target)
    refresh_search(target)
    return target, created, joined


def _empty(value) -> bool:
    return value in (None, "", [], {})


def merge(target: Item, item: NormalizedItem, now, touch_seen: bool = True) -> None:
    """Lo mejor de cada fuente: el dato que faltaba, la descripción más larga y, en los campos propios, la regla del esquema."""
    if not target.title:
        target.title = item.title
    if not target.url:
        target.url = item.url
    if len(item.description_text) > len(target.description_text or ""):
        target.description_text = item.description_text
        target.description_html = item.description_html
    for name in ("image_url", "location", "category"):
        if not getattr(target, name) and getattr(item, name):
            setattr(target, name, getattr(item, name))
    target.tags = normalize.unique([*(target.tags or []), *item.tags])[:MAX_TAGS]
    if item.published_at and (not target.has_published_date or item.published_at > target.published_at):
        target.published_at = item.published_at  # La primera fecha real que da una fuente, o se volvió a publicar: sube
    if item.expires_at:
        target.expires_at = item.expires_at
    target.attributes = merge_attributes(target.attributes or {}, item.attributes)
    if touch_seen:
        target.last_seen_at = now
        target.is_active = True


def merge_attributes(current: dict, new: dict) -> dict:
    merged = dict(current)
    for key, value in new.items():
        spec = schema.FIELDS_BY_KEY.get(key)
        old = merged.get(key)
        if _empty(value):
            continue
        if _empty(old) or spec is None:
            merged[key] = value
        elif spec.merge == "latest":
            merged[key] = value
        elif spec.merge == "longest" and len(str(value)) > len(str(old)):
            merged[key] = value
        elif spec.merge in ("max", "min"):
            try:
                merged[key] = max(old, value) if spec.merge == "max" else min(old, value)
            except TypeError:
                merged[key] = value
        elif spec.merge == "union":
            merged[key] = normalize.unique([*normalize.to_list(old), *normalize.to_list(value)])[:MAX_LIST]
    return merged


def refresh_price(item: Item) -> None:
    """El precio del elemento: el más bajo entre sus apariciones publicadas, en la moneda en que más fuentes lo dan."""
    rows = list(Appearance.objects.filter(item=item, is_listed=True, price__isnull=False).values_list("price", "currency"))
    if not rows:
        Item.objects.filter(pk=item.pk).exclude(price=None).update(price=None, currency="")
        item.price, item.currency = None, ""
        return
    counts: dict = {}
    for _, currency in rows:
        counts[currency] = counts.get(currency, 0) + 1
    currency = max(counts, key=lambda code: (counts[code], code == item.currency))
    price = min(amount for amount, code in rows if code == currency)
    if (item.price, item.currency) != (price, currency):
        Item.objects.filter(pk=item.pk).update(price=price, currency=currency)
        item.price, item.currency = price, currency


def refresh_search(item: Item) -> None:
    """El texto en el que se busca, normalizado: «ingenieria» encuentra «Ingeniería»."""
    labels = []
    for key, value in (item.attributes or {}).items():
        spec = schema.FIELDS_BY_KEY.get(key)
        if spec and spec.kind in ("text", "list"):
            labels.append(" ".join(normalize.to_list(value)) if isinstance(value, list) else str(value))
    sources = Appearance.objects.filter(item=item).values_list("source__name", flat=True)
    parts = [item.title, item.location, item.category, " ".join(item.tags or []), " ".join(labels), " ".join(sources),
             (item.description_text or "")[:SEARCHABLE_DESCRIPTION_CHARS]]
    Item.objects.filter(pk=item.pk).update(search_text=normalize.fold(" ".join(part for part in parts if part)))


# --- Lo que ya estaba ----------------------------------------------------------------------------------------------------


def touch(source, external_ids, now=None) -> int:
    """Lo que el rastreo ha vuelto a ver sin cambios: vistos ahora (aparición y elemento), sin volver a guardarlos."""
    ids = [external_id for external_id in dict.fromkeys(external_ids) if external_id]
    if not ids:
        return 0
    now = now or timezone.now()
    appearances = Appearance.objects.filter(source=source, external_id__in=ids)
    item_ids = list(appearances.values_list("item_id", flat=True))
    updated = appearances.update(last_seen_at=now, is_listed=True)
    Item.objects.filter(pk__in=item_ids).update(last_seen_at=now, is_active=True)
    return updated


def expire_stale(now=None) -> int:
    """Retira lo que ninguna fuente enseña desde hace ITEMS_STALE_AFTER_DAYS o ya ha caducado. Si vuelve a salir, se reactiva solo."""
    now = now or timezone.now()
    stale_before = now - timedelta(days=settings.ITEMS_STALE_AFTER_DAYS)
    stale = Item.objects.filter(is_active=True, last_seen_at__lt=stale_before).update(is_active=False)
    expired = Item.objects.filter(is_active=True, expires_at__lt=now).update(is_active=False)
    return stale + expired


def close_unlisted(source, since) -> int:
    """Tras recorrer entera una fuente exhaustiva (desde `since`): lo suyo que no ha salido ya no está publicado allí.

    Su aparición deja de contar (`is_listed`) y el elemento se retira si ninguna otra fuente lo publica. Si fueran a cerrarse
    demasiadas de golpe (MAX_CLOSE_RATIO), no se cierra nada: lo normal es que el recorrido se haya cortado sin avisar o que la
    fuente haya cambiado, no que se haya vendido todo en una semana. Devuelve las cerradas, o -1 si no se ha cerrado nada por eso.
    """
    listed = Appearance.objects.filter(source=source, is_listed=True)
    gone = listed.filter(last_seen_at__lt=since)
    count, active = gone.count(), listed.count()
    if count and count > active * MAX_CLOSE_RATIO:
        logger.warning("%s: la carga completa dejaría sin ver %s de %s apariciones; no se cierra nada", source.slug, count, active)
        return -1
    item_ids = list(gone.values_list("item_id", flat=True))
    gone.update(is_listed=False)
    Item.objects.filter(pk__in=item_ids, is_active=True).exclude(appearances__is_listed=True).update(is_active=False)
    for item in Item.objects.filter(pk__in=item_ids, is_active=True):
        refresh_price(item)
    return count
