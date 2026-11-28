"""Navegador para las fuentes que pintan sus datos con JavaScript (kind = "browser").

Sirve para renderizar, no para esquivar protecciones: mismo User-Agent propio que SourceHttp, pausa entre páginas, sin modo
sigiloso, sin resolver captchas y sin rotar IPs. Un desafío antibots, un 401/403/429 o un muro de login son un «no» (SourceBlocked).

    html = self.browser.get_html(url, wait_for=".card")                 # el DOM ya pintado
    calls = self.browser.get_json_responses(url, match="/api/search")   # las respuestas JSON que pide la página

Antes de usarlo, busca la API que llama la página (recon.py --render la enseña): pedirla directamente es más rápido, más barato y
más estable que pintar la página.

Lanza un Chromium local o se conecta a uno propio con BROWSER_CDP_URL (p. ej. un contenedor con Chromium). Playwright es opcional:
pip install -r requirements-browser.txt && playwright install chromium.
"""

import logging
import time

from django.conf import settings

from .base import BLOCK_STATUSES, LOGIN_WALL, SourceBlocked, SourceError, _path
from .parsing import looks_blocked

logger = logging.getLogger(__name__)

BLOCKED_RESOURCES = ("image", "media", "font")


class BrowserClient:
    def __init__(self, delay: float = 2.0, cdp_url: str | None = None, headless: bool | None = None, user_agent: str | None = None,
                 timeout_ms: int = 45_000):
        self.delay = delay
        self.cdp_url = settings.BROWSER_CDP_URL if cdp_url is None else cdp_url
        self.headless = settings.BROWSER_HEADLESS if headless is None else headless
        self.user_agent = user_agent or settings.SCRAPER_USER_AGENT
        self.timeout_ms = timeout_ms
        self.requests_made = 0
        self._playwright = None
        self._browser = None
        self._context = None
        self._last = None

    # --- Ciclo de vida ----------------------------------------------------------------------------------------------------

    def _start(self):
        if self._context is not None:
            return self._context
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise SourceError("Falta Playwright: pip install -r requirements-browser.txt && playwright install chromium") from exc
        self._playwright = sync_playwright().start()
        try:
            if self.cdp_url:
                self._browser = self._playwright.chromium.connect_over_cdp(self.cdp_url)
            else:
                self._browser = self._playwright.chromium.launch(headless=self.headless)
            self._context = self._browser.new_context(user_agent=self.user_agent, locale="es-ES")
            self._context.route("**/*", lambda route: route.abort() if route.request.resource_type in BLOCKED_RESOURCES else route.continue_())
        except Exception as exc:
            self.close()
            raise SourceError(f"No se pudo abrir el navegador: {str(exc).splitlines()[0][:200]}") from exc
        return self._context

    def close(self) -> None:
        for closer in (lambda: self._context and self._context.close(), lambda: self._browser and self._browser.close(),
                       lambda: self._playwright and self._playwright.stop()):
            try:
                closer()
            except Exception:  # Cerrar no puede tumbar el rastreo
                logger.debug("Error cerrando el navegador", exc_info=True)
        self._context = self._browser = self._playwright = None

    def _wait_turn(self) -> None:
        if self._last is not None:
            pending = self.delay - (time.monotonic() - self._last)
            if pending > 0:
                time.sleep(pending)
        self._last = time.monotonic()

    # --- Páginas ----------------------------------------------------------------------------------------------------------

    def _open(self, url: str, wait_for: str | None, on_response=None):
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        context = self._start()
        self._wait_turn()
        self.requests_made += 1
        page = context.new_page()
        if on_response is not None:
            page.on("response", on_response)
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            status = response.status if response else None
            if status in BLOCK_STATUSES:
                raise SourceBlocked(f"La fuente ha respondido HTTP {status} al navegador", status=status)
            if wait_for:
                try:
                    page.wait_for_selector(wait_for, timeout=20_000)
                except PlaywrightTimeout:
                    html = page.content()
                    if looks_blocked(html):
                        raise SourceBlocked(f"Página de comprobación en {url}") from None
                    raise SourceError(f"No aparece {wait_for} en {url}: ¿ha cambiado la página?") from None
            try:
                page.wait_for_load_state("networkidle", timeout=10_000)
            except PlaywrightTimeout:
                pass  # Hay webs que nunca dejan la red quieta: con lo cargado basta
            html = page.content()
        except (SourceBlocked, SourceError):
            page.close()
            raise
        except PlaywrightError as exc:
            page.close()
            raise SourceError(f"El navegador falló en {url}: {str(exc).splitlines()[0][:200]}") from exc
        if looks_blocked(html):
            page.close()
            raise SourceBlocked(f"Página de comprobación en {url}")
        if page.url != url and LOGIN_WALL.search(_path(page.url)) and not LOGIN_WALL.search(_path(url)):
            page.close()
            raise SourceBlocked(f"La fuente ha llevado al navegador a una página de acceso: {page.url[:120]}")
        if status and status >= 400:
            page.close()
            raise SourceError(f"HTTP {status} en {url}")
        return page, html

    def get_html(self, url: str, wait_for: str | None = None) -> str:
        """El HTML ya pintado. `wait_for`: un selector CSS que tiene que aparecer (si no, la página ha cambiado o está bloqueada)."""
        page, html = self._open(url, wait_for)
        page.close()
        return html

    def get_json_responses(self, url: str, match: str, wait_for: str | None = None) -> list:
        """Los cuerpos JSON de las peticiones que hace la página cuya URL contiene `match`, en el orden en que llegan."""
        captured = []
        page, _ = self._open(url, wait_for, on_response=lambda response: captured.append(response) if match in response.url else None)
        bodies = []
        for response in captured:
            try:
                bodies.append(response.json())
            except Exception:  # Respuestas que no son JSON o ya no están en memoria
                continue
        page.close()
        return bodies
