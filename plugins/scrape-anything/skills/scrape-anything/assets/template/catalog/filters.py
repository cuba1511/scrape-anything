"""Los filtros del catálogo: los mismos para la web y para la API (`ItemFilters.from_query` → `apply`).

Los comunes (texto, fuente, categoría, precio, orden) y los de los campos propios con `filter` en catalog/schema.py: choice
(`?availability=In+stock`), range (`?rating_min=3&rating_max=5`), contains (`?company=acme`) y bool (`?remote=1`).
"""

from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.db.models import Q

from . import normalize, schema

SORTS = {
    "recent": ("-published_at", "-id"),
    "price": ("price", "-published_at"),
    "-price": ("-price", "-published_at"),
    "title": ("title", "id"),
}
SORT_LABELS = {"recent": "Más recientes", "price": "Precio: de menor a mayor", "-price": "Precio: de mayor a menor", "title": "Título"}


@dataclass
class ItemFilters:
    q: str = ""
    source: str = ""
    category: str = ""
    price_min: object = None
    price_max: object = None
    sort: str = "recent"
    include_inactive: bool = False
    attributes: dict = field(default_factory=dict)  # clave → valor (choice, contains, bool) o (mínimo, máximo) (range)

    @classmethod
    def from_query(cls, query) -> "ItemFilters":
        """Desde request.GET (o un dict). Lo que no se entiende se ignora: un filtro roto no da un error, da todos."""
        def get(name):
            value = query.get(name, "")
            return value.strip() if isinstance(value, str) else value

        attributes = {}
        for spec in schema.FIELDS:
            if spec.filter in ("choice", "contains") and get(spec.key):
                attributes[spec.key] = str(get(spec.key))[:200]
            elif spec.filter == "bool" and get(spec.key):
                value = normalize.to_bool(get(spec.key))
                if value is not None:
                    attributes[spec.key] = value
            elif spec.filter == "range":
                low, high = normalize.to_float(get(f"{spec.key}_min")), normalize.to_float(get(f"{spec.key}_max"))
                if low is not None or high is not None:
                    attributes[spec.key] = (low, high)
        sort = get("sort") or "recent"
        return cls(
            q=str(get("q") or "")[:200],
            source=str(get("source") or "")[:40],
            category=str(get("category") or "")[:120],
            price_min=normalize.to_decimal(get("price_min")),
            price_max=normalize.to_decimal(get("price_max")),
            sort=sort if sort in SORTS else "recent",
            include_inactive=normalize.to_bool(get("inactive")) is True,
            attributes=attributes,
        )

    def apply(self, queryset):
        if not self.include_inactive:
            queryset = queryset.filter(is_active=True)
        for token in normalize.fold(self.q).split()[:8]:
            queryset = queryset.filter(search_text__contains=token)
        if self.source:
            queryset = queryset.filter(appearances__source__slug=self.source, appearances__is_listed=True)
        if self.category:
            queryset = queryset.filter(category=self.category)
        if self.price_min is not None:
            queryset = queryset.filter(price__gte=self.price_min)
        if self.price_max is not None:
            queryset = queryset.filter(price__lte=self.price_max)
        for key, value in self.attributes.items():
            spec = schema.FIELDS_BY_KEY[key]
            if spec.filter == "range":
                low, high = value
                if low is not None:
                    queryset = queryset.filter(**{f"attributes__{key}__gte": low})
                if high is not None:
                    queryset = queryset.filter(**{f"attributes__{key}__lte": high})
            elif spec.filter == "contains":
                queryset = queryset.filter(**{f"attributes__{key}__icontains": value})
            elif spec.filter == "bool":
                queryset = queryset.filter(Q(**{f"attributes__{key}": value}))
            else:
                queryset = queryset.filter(**{f"attributes__{key}": value})
        order = SORTS[self.sort]
        if self.sort in ("price", "-price"):
            queryset = queryset.exclude(price=None)
        return queryset.order_by(*order).distinct()

    def to_query(self, **changes) -> str:
        """La query string de estos filtros (para la paginación y los enlaces), con los cambios que se pidan."""
        params = {"q": self.q, "source": self.source, "category": self.category,
                  "price_min": self.price_min if self.price_min is not None else "",
                  "price_max": self.price_max if self.price_max is not None else "",
                  "sort": "" if self.sort == "recent" else self.sort, "inactive": "1" if self.include_inactive else ""}
        for key, value in self.attributes.items():
            if isinstance(value, tuple):
                params[f"{key}_min"] = "" if value[0] is None else _number(value[0])
                params[f"{key}_max"] = "" if value[1] is None else _number(value[1])
            else:
                params[key] = "1" if value is True else "0" if value is False else value
        params.update(changes)
        return urlencode({key: value for key, value in params.items() if value not in ("", None)})

    @property
    def active(self) -> bool:
        return bool(self.q or self.source or self.category or self.price_min is not None or self.price_max is not None or self.attributes)


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)
