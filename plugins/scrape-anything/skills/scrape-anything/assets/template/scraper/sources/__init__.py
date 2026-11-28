"""Las fuentes: una clase por fuente (patrón Strategy).

Para añadir una: subclase de `SourceAdapter` en este paquete, añadirla a `SOURCES` y su batería de contrato con respuestas reales
guardadas en scraper/tests/fixtures/<slug>/ (paso a paso: AGENTS.md, «Añadir una fuente»). El resto (limpiar, deduplicar,
guardar, programar, pausar, enseñar) es común.
"""

from .base import RawItem, Search, SearchPage, SourceAdapter, SourceBlocked, SourceError, SourceHttp, Walk
from .demo import DemoSource

SOURCES: dict[str, type[SourceAdapter]] = {
    adapter.slug: adapter
    for adapter in (
        DemoSource,
    )
}


def get_source(slug: str, http: SourceHttp | None = None, browser=None) -> SourceAdapter:
    return SOURCES[slug](http=http, browser=browser)


__all__ = ["SOURCES", "RawItem", "Search", "SearchPage", "SourceAdapter", "SourceBlocked", "SourceError", "SourceHttp", "Walk", "get_source"]
