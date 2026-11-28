"""Qué se guarda de cada elemento («__SA_ITEM__») en este agregador: sus campos propios, cuándo dos apariciones son lo mismo y qué entra.

Es lo único del motor que depende del dominio, junto con las fuentes (scraper/sources/). Lo común (título, enlace, descripción,
imagen, precio, ubicación, categoría, etiquetas y fechas) son columnas de `catalog.Item`; lo propio de este dominio (habitaciones,
empresa, fecha del evento, valoración...) se declara aquí y se guarda en `Item.attributes`. De esta lista salen la normalización al
guardar, la mezcla entre fuentes, los filtros de la web y de la API, la ficha y el admin. Cambiarla no necesita migración: con
`manage.py reparse` se vuelve a leer lo guardado. Si un campo se filtra mucho y hay muchos datos, conviene pasarlo a columna.

Ahora mismo describe la fuente de ejemplo (libros de books.toscrape.com): sustitúyelo por los campos acordados.
"""

from dataclasses import dataclass

from .normalize import key_text

ITEM_LABEL = "__SA_ITEM__"
ITEMS_LABEL = "__SA_ITEMS__"

KINDS = ("text", "int", "decimal", "bool", "date", "datetime", "list", "url")
FILTERS = ("", "choice", "range", "contains", "bool")
MERGES = ("first", "latest", "longest", "max", "min", "union")


@dataclass(frozen=True)
class Field:
    """Un campo propio del dominio. `key` es su nombre en RawItem.attributes y en Item.attributes."""

    key: str
    label: str
    kind: str = "text"  # text | int | decimal | bool | date | datetime | list | url
    filter: str = ""  # Cómo se filtra en la web y la API: "" (no se filtra) | choice | range | contains | bool
    # Si dos fuentes lo dan distinto: first (manda el primero; se rellena si faltaba) | latest (manda el último) | longest | max | min
    # | union (listas: se juntan)
    merge: str = "first"
    unit: str = ""  # Para enseñarlo: "m²", "€/mes", "★"
    in_card: bool = False  # ¿Sale en la tarjeta del listado? (siempre sale en la ficha)


FIELDS: tuple = (
    Field("rating", "Valoración", kind="int", filter="range", merge="max", unit="★", in_card=True),
    Field("availability", "Disponibilidad", filter="choice", merge="latest", in_card=True),
    Field("stock", "Existencias", kind="int", filter="range", merge="latest"),
    Field("upc", "UPC"),
    Field("reviews", "Opiniones", kind="int", merge="max"),
)

# Columnas comunes que tienen sentido en este dominio: las demás no se enseñan ni se filtran (un agregador de noticias no tiene precio)
CORE_FIELDS = {"price", "image_url", "category", "description"}  # + "location", "tags" si las dan las fuentes


def dedup_key(item) -> str | None:
    """Lo que hace que dos apariciones de fuentes distintas sean el mismo elemento. None: no se junta con nada de otra fuente.

    `item` es un catalog.ingest.NormalizedItem (title, url, price, currency, location, category, attributes...), ya limpio.
    Un criterio flojo junta cosas distintas (dos «Piso en venta» de la misma ciudad no son el mismo piso) y uno demasiado estricto
    deja duplicados: mejor un duplicado que dos cosas mezcladas. Lo mejor es un identificador común (ISBN, UPC, referencia
    catastral, código de oferta); si no lo hay, varios campos normalizados con key_text (empresa + puesto + ciudad).
    """
    upc = key_text(item.attributes.get("upc"))
    return f"upc:{upc}" if upc else None


def in_scope(item) -> tuple:
    """(¿entra en el catálogo?, motivo si no). Lo que no entra no se guarda: se cuenta en el rastreo con su motivo (fuera de ámbito)."""
    return True, ""


FIELDS_BY_KEY = {field.key: field for field in FIELDS}
