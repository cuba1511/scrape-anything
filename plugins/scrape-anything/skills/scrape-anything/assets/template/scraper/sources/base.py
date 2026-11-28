"""Lo común a todas las fuentes: qué es un elemento en bruto, cómo se pide y qué hacer si la fuente dice que no.

Patrón Strategy, como los portales de Rentadar y las fuentes de JobRadar: cada fuente es una subclase de `SourceAdapter` en
este paquete, registrada en `SOURCES` (sources/__init__.py). Una fuente solo sabe dos cosas:

- traer sus datos tal cual: `fetch()`, o, si tiene páginas, `searches()` + `search_page()` (la base las recorre según `Walk`);
- pasarlos a campos comunes: `parse(payload) -> RawItem`, sin tocar la red.

Si su listado no trae todo, `details = True` y `fetch_details(payload)` pide la ficha de cada elemento nuevo o cambiado.
Todo lo demás (limpiar, deduplicar, guardar, programar, pausar, enseñar) es común y no sabe de qué fuente viene nada.

Reglas de todas las fuentes, y están aquí para que ninguna se las salte:
- Nos identificamos con un User-Agent propio (SCRAPER_USER_AGENT). No nos hacemos pasar por un navegador.
- Un 401, 403, 407, 429, 451, una página de comprobación antibots o un muro de login significan «no»: se para y la fuente queda en
  pausa (SCRAPER_BLOCK_PAUSE_HOURS). Ni reintentos ni rodeos.
- Entre petición y petición hay una pausa (`request_delay`) y cada fuente tiene un intervalo mínimo entre rastreos
  (`min_interval_hours`), venga de donde venga la petición.
- Solo se reintenta lo que es fallo del servidor o de la red (5xx, sin respuesta), con espera creciente.
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from typing import Callable, Iterator
from urllib.parse import urlsplit

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

BLOCK_STATUSES = frozenset({401, 403, 407, 429, 451, 999})
RETRY_STATUSES = frozenset({500, 502, 503, 504})
MAX_ATTEMPTS = 3
SEEN_RATIO = 0.5  # Con al menos esta parte de una página ya guardada, lo que sigue ya lo teníamos (las fuentes intercalan renovados)
KINDS = ("api", "feed", "html", "browser", "manual")

# Página de comprobación: por el título (como JobRadar) o por marcas que solo están en las páginas de desafío. No vale buscar
# "challenge-platform" (Cloudflare lo inyecta también en páginas buenas) ni un reCAPTCHA (hay fichas buenas con uno en su formulario)
BLOCK_TITLE = re.compile(
    r"<title[^>]*>[^<]{0,80}(just a moment|un momento|attention required|security check|access denied|are you a robot|"
    r"are you human|verify you are human|captcha|pardon our interruption|request blocked|bot check)",
    re.IGNORECASE,
)
BLOCK_MARKERS = re.compile(r"_cf_chl_opt|_Incapsula_Resource|px-captcha|captcha-delivery\.com|Pardon Our Interruption", re.IGNORECASE)
CHALLENGE_HEADERS = (("cf-mitigated", "challenge"), ("x-vercel-mitigated", "challenge"), ("x-amzn-waf-action", "challenge"),
                     ("x-amzn-waf-action", "captcha"))
LOGIN_WALL = re.compile(r"/(?:login|log-in|signin|sign-in|sign_in|authwall|checkpoint|account/login|accounts/login|users/sign_in|"
                        r"session/new|iniciar-sesion)(?:/|\?|$|\.)", re.IGNORECASE)


class SourceError(Exception):
    """La fuente ha fallado: red, formato inesperado, una página que ya no existe..."""


class SourceBlocked(SourceError):
    """La fuente nos ha dicho que no. No se reintenta: la fuente queda en pausa."""

    def __init__(self, message: str = "", status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class RawItem:
    """Un elemento tal como lo da la fuente, ya en campos comunes. Sin limpiar: de eso se ocupa catalog.ingest.

    Los campos propios del dominio (los de catalog/schema.py: habitaciones, empresa, valoración...) van en `attributes`.
    """

    external_id: str  # Id estable en la fuente (el suyo; si no tiene, el slug de su URL)
    url: str  # Enlace a la ficha original
    title: str
    description: str = ""  # HTML o texto, como venga
    image_url: str = ""
    price: object = None  # Número o texto ("1.250 €"): se normaliza al guardar
    currency: str = ""  # ISO 4217 (EUR, USD...)
    location: str = ""
    category: str = ""
    tags: list = field(default_factory=list)
    published_at: datetime | None = None  # Lo que dice la fuente; si no lo dice, None (se usa cuándo lo vimos)
    expires_at: datetime | None = None
    attributes: dict = field(default_factory=dict)


@dataclass
class Search:
    """Una parte del catálogo de una fuente que se recorre página a página: una categoría, una ciudad, unas palabras clave."""

    label: str  # Para el log y el panel: «pisos · Madrid», «python · remoto»
    params: dict = field(default_factory=dict)


@dataclass
class SearchPage:
    """Una página de una búsqueda. `next` es lo que pide la siguiente (número, cursor o desplazamiento); None si no hay más."""

    items: list
    next: object = None


@dataclass
class Walk:
    """Hasta dónde se recorre cada búsqueda en un rastreo.

    Rastreo periódico: hasta `max_pages`, pero para en cuanto al menos la mitad de una página ya la teníamos (`known` dice cuántos de
    esos ids hay guardados). Carga completa (backfill): sin `known`, hasta el final o hasta `max_pages`.
    """

    max_pages: int
    known: Callable[[list], int] | None = None
    complete: bool = True  # ¿Han llegado todas las búsquedas a su final? Si alguna paró antes, no se sabe qué falta
    pages: int = 0


class SourceHttp:
    """Cliente HTTP de una fuente: pausa entre peticiones, reintento solo ante errores del servidor y parada ante un no."""

    def __init__(self, delay: float = 1.5, session=None, sleep=time.sleep, user_agent: str | None = None):
        self.delay = delay
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent or settings.SCRAPER_USER_AGENT, "Accept-Language": "es-ES,es;q=0.9,en;q=0.8"})
        self.sleep = sleep
        self.requests_made = 0
        self.bytes_received = 0
        self._last_request_at = None

    def _wait_turn(self) -> None:
        if self._last_request_at is not None:
            pending = self.delay - (time.monotonic() - self._last_request_at)
            if pending > 0:
                self.sleep(pending)
        self._last_request_at = time.monotonic()

    def request(self, method: str, url: str, **kwargs):
        kwargs.setdefault("timeout", settings.SCRAPER_TIMEOUT_SECONDS)
        last_error = "sin respuesta"
        for attempt in range(MAX_ATTEMPTS):
            self._wait_turn()
            self.requests_made += 1
            try:
                response = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                last_error = type(exc).__name__
                logger.warning("Fallo de red en %s (intento %s): %s", url, attempt + 1, exc)
            else:
                self.bytes_received += len(response.content or b"")
                if response.status_code in RETRY_STATUSES and not _challenge(response):
                    last_error = f"HTTP {response.status_code}"
                    logger.warning("%s en %s (intento %s)", last_error, url, attempt + 1)
                else:
                    return self._checked(response, url)
            if attempt + 1 < MAX_ATTEMPTS:
                self.sleep(2 ** (attempt + 1))
        raise SourceError(f"{last_error} tras {MAX_ATTEMPTS} intentos en {url}")

    @staticmethod
    def _checked(response, url: str):
        status = response.status_code
        if status in BLOCK_STATUSES or _challenge(response):
            limits = rate_limit_note(response.headers or {})
            raise SourceBlocked(f"La fuente ha respondido HTTP {status}" + (" con una página de comprobación" if status < 400 else "")
                                + (f" ({limits})" if limits else ""), status=status)
        final_url = str(getattr(response, "url", "") or url)
        if final_url != url and LOGIN_WALL.search(_path(final_url)) and not LOGIN_WALL.search(_path(url)):
            raise SourceBlocked(f"La fuente ha redirigido a una página de acceso: {final_url[:120]}", status=status)
        if status >= 400:
            raise SourceError(f"HTTP {status} en {url}")
        return response

    def get_json(self, url: str, **kwargs):
        response = self.request("GET", url, headers={"Accept": "application/json"}, **kwargs)
        return _json(response, url)

    def post_json(self, url: str, payload: dict, **kwargs):
        response = self.request("POST", url, json=payload, headers={"Accept": "application/json"}, **kwargs)
        return _json(response, url)

    def get_text(self, url: str, **kwargs) -> str:
        return _text(self.request("GET", url, **kwargs))


def _path(url: str) -> str:
    parts = urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")


def _challenge(response) -> bool:
    """¿Es una página de comprobación antibots, aunque venga con 200 o 503?"""
    headers = response.headers or {}
    if any(value in str(headers.get(name, "")).lower() for name, value in CHALLENGE_HEADERS):
        return True
    if "html" not in str(headers.get("Content-Type", "")).lower():
        return False
    content = response.content or b""
    head = content[:6000].decode("utf-8", errors="ignore")
    if BLOCK_TITLE.search(head):
        return True
    # Las páginas de desafío son pequeñas; en una página de verdad (grande) estas marcas pueden ser de un script
    return len(content) < 100_000 and bool(BLOCK_MARKERS.search(content.decode("utf-8", errors="ignore")))


def _text(response) -> str:
    """El texto con su codificación de verdad: sin charset en la cabecera, requests supone ISO-8859-1 y «£» sale «Â£»."""
    if "charset" not in str(response.headers.get("Content-Type", "")).lower():
        meta = re.search(rb"""<meta[^>]+charset=["']?([\w.-]+)""", (response.content or b"")[:4096], re.IGNORECASE)
        response.encoding = meta.group(1).decode("ascii") if meta else (response.apparent_encoding or "utf-8")
    return response.text


RATE_LIMIT_HEADERS = (
    ("Retry-After", "volver en {} s"),
    ("X-RateLimit-Limit", "límite {}"),
    ("X-RateLimit-Remaining", "quedan {}"),
    ("X-RateLimit-Reset", "se renueva {}"),
)


def rate_limit_note(headers) -> str:
    """Lo que dice la fuente de sus límites al cortarnos. Solo se apunta, para saber qué límite ha sido: no hace que se reintente."""
    parts = []
    for name, template in RATE_LIMIT_HEADERS:
        value = str(headers.get(name, "") or "").strip()[:40]
        if not value:
            continue
        if name == "X-RateLimit-Reset" and value.isdigit() and len(value) <= 11:
            value = datetime.fromtimestamp(int(value), tz=dt_timezone.utc).strftime("%d/%m %H:%M UTC")
        parts.append(template.format(value))
    return "; ".join(parts)


def _json(response, url: str):
    try:
        return response.json()
    except ValueError:
        pass
    try:  # Un salto de línea sin escapar dentro de un texto no hace que el resto deje de ser JSON
        return json.loads(_text(response), strict=False)
    except ValueError as exc:
        raise SourceError(f"Respuesta que no es JSON en {url}") from exc


class SourceAdapter:
    """Una fuente. `fetch` trae los datos tal cual; `parse` los pasa a `RawItem` y no toca la red."""

    slug = ""  # Id en la BD, en las URLs y en tests/fixtures/<slug>/: minúsculas, números, - y _
    name = ""  # Cómo se llama en el panel y en la web
    homepage = ""
    kind = "api"  # api, feed, html, browser (la pinta JavaScript: BrowserClient) o manual (no se rastrea)
    access_note = ""  # Cómo accedemos y qué dicen su robots.txt y sus condiciones (con fecha). Se enseña en el panel
    setup_hint = ""  # Qué hacer si falta configuración
    required_settings: tuple = ()  # Settings que tienen que tener valor (claves de API)
    default_enabled = True
    min_interval_hours = 6  # Nunca más a menudo que esto: lo que pida la fuente (Crawl-delay, condiciones) o algo razonable
    request_delay = 1.5  # Segundos entre peticiones
    # Fuentes por páginas (`search_page`). Páginas por búsqueda en un rastreo periódico: para antes si ya las tenía
    max_pages = 1
    backfill_max_pages = 0  # Páginas por búsqueda en una carga completa (`manage.py backfill`). 0: no la admite
    backfill_every_days = 0  # Cada cuántos días la lanza sola el programador, también la primera vez. 0: solo a mano
    # Una carga completa ve todo lo que la fuente publica: lo suyo que no sale ya no está publicado y se retira. No vale para las
    # que buscan por palabras clave o cuya API da solo una parte (lo que no sale puede seguir publicado)
    is_exhaustive = False
    # Listado + ficha: con `details`, cada elemento nuevo (o con otra `signature`) pide su ficha con `fetch_details` antes de `parse`;
    # lo ya guardado con la misma `signature` solo se marca como visto. Como mucho `details_per_run` fichas por rastreo periódico:
    # el resto espera al siguiente
    details = False
    details_per_run = 100

    def __init__(self, http: SourceHttp | None = None, browser=None):
        self.http = http or SourceHttp(delay=self.request_delay)
        self._browser = browser
        self.walk = Walk(max_pages=self.max_pages)

    # --- Configuración -------------------------------------------------------------------------------------------------

    @classmethod
    def is_configured(cls) -> bool:
        return all(getattr(settings, name, "") for name in cls.required_settings)

    @classmethod
    def paginated(cls) -> bool:
        """¿Se recorre por páginas? Las de un solo listado (un RSS, una API que lo da todo de una vez) sobrescriben `fetch`."""
        return cls.search_page is not SourceAdapter.search_page

    @property
    def browser(self):
        """El navegador, solo si hace falta (kind = "browser"). Se cierra con `close()` al acabar el rastreo."""
        if self._browser is None:
            from .browser import BrowserClient

            self._browser = BrowserClient(delay=self.request_delay)
        return self._browser

    @property
    def requests_made(self) -> int:
        return self.http.requests_made + (self._browser.requests_made if self._browser is not None else 0)

    def close(self) -> None:
        if self._browser is not None and hasattr(self._browser, "close"):
            self._browser.close()

    # --- Traer ---------------------------------------------------------------------------------------------------------

    def fetch(self) -> Iterator[dict]:
        """Los elementos en bruto (dicts): cada búsqueda, página a página, hasta donde diga `self.walk`."""
        if not self.paginated():
            raise NotImplementedError(f"{self.name}: implementa fetch() o searches() + search_page()")
        for search in self.searches():
            yield from self._walk(search)

    def searches(self) -> list[Search]:
        """En qué partes se recorre el catálogo: categorías, ciudades, palabras clave... Por defecto, una sola."""
        return [Search("todo")]

    def search_page(self, search: Search, cursor) -> SearchPage:
        """Una página de una búsqueda. `cursor` es el `next` de la anterior; None en la primera."""
        raise NotImplementedError

    def fetch_details(self, payload: dict) -> dict:
        """Con `details = True`: pide la ficha del elemento y devuelve su payload completado con lo que trae."""
        return payload

    def signature(self, payload: dict) -> str:
        """Lo que dice el listado de un elemento y, si cambia, obliga a pedir su ficha otra vez (p. ej. el precio). Vacío: nunca."""
        return ""

    def item_id(self, payload: dict) -> str | None:
        """El id con el que se guardaría. None si no se entiende: ya lo contará la ingesta."""
        try:
            value = self.parse(payload).external_id
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            value = (payload.get("external_id") or payload.get("id")) if isinstance(payload, dict) else None
        return str(value or "").strip()[:200] or None

    def _walk(self, search: Search) -> Iterator[dict]:
        cursor = None
        for number in range(1, self.walk.max_pages + 1):
            page = self.search_page(search, cursor)
            self.walk.pages += 1
            seen = self._seen_before(page.items)  # Antes de entregarlas: después ya estarán guardadas
            yield from page.items
            if page.next is None or not page.items:
                return
            if seen:
                self.walk.complete = False  # Se supone que lo que sigue ya lo teníamos, pero no se ha visto
                logger.info("%s, %s: la página %s ya la teníamos casi entera; lo que sigue también", self.name, search.label, number)
                return
            cursor = page.next
        self.walk.complete = False
        if self.walk.known is None:  # En un rastreo periódico parar en el tope es lo normal; en una carga completa, no
            logger.info("%s, %s: parada en el tope de %s páginas sin llegar al final", self.name, search.label, self.walk.max_pages)

    def _seen_before(self, items: list) -> bool:
        if self.walk.known is None or not items:
            return False
        ids = [item_id for item_id in map(self.item_id, items) if item_id]
        return bool(ids) and self.walk.known(ids) >= len(ids) * SEEN_RATIO

    # --- Leer ----------------------------------------------------------------------------------------------------------

    def parse(self, payload: dict) -> RawItem:
        """Un elemento en bruto → RawItem. Sin red: solo lee el payload (así `manage.py reparse` puede repetirlo)."""
        raise NotImplementedError
