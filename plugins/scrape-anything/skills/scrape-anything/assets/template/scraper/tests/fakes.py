"""Piezas para probar sin red: respuestas y sesiones falsas (con requests.Response de verdad) y fuentes de mentira para el motor."""

import json
import mimetypes
import os

import requests
from requests.structures import CaseInsensitiveDict

from scraper.capture import FIXTURES, read_fixture
from scraper.sources.base import RawItem, SearchPage, SourceAdapter, SourceHttp

CONTENT_TYPES = {".json": "application/json", ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8",
                 ".xml": "application/xml; charset=utf-8", ".rss": "application/rss+xml; charset=utf-8", ".txt": "text/plain; charset=utf-8"}


def fake_response(status: int = 200, body=None, text: str | None = None, url: str = "https://example.com/", headers: dict | None = None,
                  content: bytes | None = None, content_type: str | None = None) -> requests.Response:
    """Una requests.Response de verdad, sin red: `.json()`, `.text` y la codificación se comportan como en el rastreo."""
    response = requests.Response()
    response.status_code = status
    response.url = url
    if content is None:
        if body is not None:
            content = json.dumps(body).encode()
            content_type = content_type or "application/json"
        else:
            content = (text or "").encode("utf-8")
            content_type = content_type or "text/html; charset=utf-8"
    response._content = content
    response.headers = CaseInsensitiveDict({"Content-Type": content_type or "application/octet-stream", **(headers or {})})
    match = None if "charset=" not in response.headers["Content-Type"] else response.headers["Content-Type"].split("charset=")[-1]
    response.encoding = match
    return response


class FakeSession:
    """Devuelve las respuestas en orden (o lanza la excepción que toque) y apunta qué se ha pedido."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs.get("params")))
        if not self.responses:
            raise AssertionError(f"Petición de más: {method} {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def http(*responses) -> SourceHttp:
    return SourceHttp(delay=0, session=FakeSession(*responses), sleep=lambda seconds: None)


class FixtureSession:
    """Sirve las respuestas guardadas en scraper/tests/fixtures/<slug>/ según la URL pedida (con sus parámetros)."""

    def __init__(self, slug: str, pages: dict, root: str = FIXTURES):
        self.slug = slug
        self.pages = pages
        self.root = root
        self.headers = {}
        self.calls = []

    def request(self, method, url, params=None, **kwargs):
        full = requests.Request(method, url, params=params).prepare().url
        self.calls.append(full)
        entry = self.pages.get(full, self.pages.get(url))
        if entry is None:
            raise AssertionError(f"Falta la página guardada de {full}: añádela a `pages` (y guárdala con manage.py capture_page)")
        name, status = (entry, 200) if isinstance(entry, str) else entry
        path = os.path.join(self.root, self.slug, name) if not os.path.isabs(name) else name
        if not os.path.exists(path):
            raise AssertionError(f"No existe {path}")
        extension = os.path.splitext(name[:-3] if name.endswith(".gz") else name)[1].lower()
        content_type = CONTENT_TYPES.get(extension) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        return fake_response(status=status, content=read_fixture(path), url=full, content_type=content_type)


def fixture_http(slug: str, pages: dict) -> SourceHttp:
    return SourceHttp(delay=0, session=FixtureSession(slug, pages), sleep=lambda seconds: None)


# --- Fuentes de mentira para probar el motor ---------------------------------------------------------------------------------


def make_item(index: int, **changes) -> dict:
    payload = {"id": f"x{index}", "url": f"https://fake.example/items/{index}", "title": f"Elemento {index}", "price": f"{10 + index},00 €",
               "upc": f"upc-{index}"}
    payload.update(changes)
    return payload


class FakeSource(SourceAdapter):
    """Una fuente sin red: `pages` es la lista de páginas (listas de payloads) de su única búsqueda. `error` se lanza en esa página."""

    slug = "fake"
    name = "Fuente de prueba"
    homepage = "https://fake.example/"
    access_note = "De mentira, para los tests"
    min_interval_hours = 6
    request_delay = 0
    max_pages = 3
    backfill_max_pages = 50
    pages: list = []
    errors: dict = {}  # número de página (desde 0) → excepción
    detail_calls: list = []

    def search_page(self, search, cursor):
        index = cursor or 0
        self.http.requests_made += 1
        if index in self.errors:
            raise self.errors[index]
        items = self.pages[index] if index < len(self.pages) else []
        return SearchPage(list(items), index + 1 if index + 1 < len(self.pages) else None)

    def item_id(self, payload):
        return payload.get("id")

    def parse(self, payload):
        return RawItem(external_id=payload["id"], url=payload["url"], title=payload["title"], price=payload.get("price"),
                       currency="EUR" if payload.get("price") else "", description=payload.get("description", ""),
                       attributes={"upc": payload.get("upc"), "rating": payload.get("rating")})


def fake_source(slug="fake", pages=None, errors=None, **attributes) -> type:
    """Una subclase de FakeSource con sus páginas y atributos (details, is_exhaustive...). Regístrala con patch.dict(SOURCES, {...})."""
    return type(f"Fake_{slug}", (FakeSource,), {"slug": slug, "name": f"Fuente {slug}", "pages": pages or [], "errors": errors or {},
                                                 "detail_calls": [], **attributes})
