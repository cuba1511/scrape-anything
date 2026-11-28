#!/usr/bin/env python3
"""Reconocimiento de fuentes para un agregador: qué se puede rastrear, cómo, y qué está protegido.

    python3 recon.py --out recon/ https://ejemplo.com/listado https://otra.com/api/items
    python3 recon.py --out recon/ --file urls.txt [--render] [--bot-name MiBot] [--contact https://mi.web/bot]

Por cada URL:
- robots.txt (RFC 9309, con comodines `*` y `$`, que `urllib.robotparser` no entiende), su Crawl-delay, sus sitemaps y si
  excluye a los agentes de IA.
- Una sola petición educada, con un User-Agent propio que dice qué es (sin hacerse pasar por un navegador).
- Señales de protección: Cloudflare, DataDome, Akamai, PerimeterX, Imperva, Kasada, AWS WAF, Sucuri, Vercel, DDoS-Guard,
  captchas y muros de login.
- Lo que trae: API JSON, RSS/Atom, sitemap, JSON-LD, estado incrustado (__NEXT_DATA__, window.__X__, application/json...),
  las listas de elementos dentro de ese JSON (con sus claves y un ejemplo), plataforma (Shopify, WordPress, Greenhouse...),
  paginación, bloques repetidos del HTML y enlaces a condiciones o a una API.

Deja en --out: report.md (para leer), report.json (para máquinas) y una carpeta por URL con lo descargado.

No reintenta ni rodea bloqueos: un 401, 403, 429 o una página de comprobación se apuntan como «protegida» y ya.
Por defecto no pide una URL que robots.txt no permite (--check-disallowed la pide una vez, si la persona lo decide).
Solo biblioteca estándar. --render usa Playwright si está instalado (pip install playwright && playwright install chromium)
para ver la página renderizada y las llamadas JSON que hace.
"""

from __future__ import annotations

import argparse
import http.client
import http.cookiejar
import json
import math
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

VERSION = "1.0"
DEFAULT_BOT = "ScrapeAnythingBot"
MAX_BYTES = 8 * 1024 * 1024
SITEMAP_MAX_BYTES = 2 * 1024 * 1024
MAX_ARTIFACT_BYTES = 5 * 1024 * 1024
CRAWL_DELAY_CAP = 30.0

BLOCK_STATUSES = frozenset({401, 403, 407, 429, 451, 999})
AI_AGENTS = (
    "GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "anthropic-ai",
    "CCBot", "Google-Extended", "PerplexityBot", "Bytespider", "Amazonbot", "Applebot-Extended", "meta-externalagent",
    "cohere-ai",
)

VERDICTS = {
    "api": "✅ API JSON",
    "feed": "✅ Feed RSS/Atom",
    "sitemap": "ℹ️ Sitemap",
    "structured": "✅ Datos estructurados",
    "html": "✅ HTML de servidor",
    "js": "⚠️ Se pinta en el navegador",
    "blocked": "⛔ Protegida (antibots)",
    "login": "⛔ Pide iniciar sesión",
    "disallowed": "⛔ robots.txt no lo permite",
    "error": "❌ Error",
}

# --- Protección ------------------------------------------------------------------------------------------------------
# `presence`: el proveedor está delante de la web (puede bloquear con más volumen). `challenge`: esta respuesta ES su página
# de bloqueo. Cuidado con los falsos positivos: Cloudflare inyecta /cdn-cgi/challenge-platform/ también en páginas buenas, y
# el tag de DataDome o el sensor de PerimeterX están en páginas que se sirven bien. Por eso solo cuentan como bloqueo las marcas
# de su página de desafío.
VENDORS = {
    "Cloudflare": {
        "headers": ("cf-ray", "cf-cache-status", "cf-mitigated"),
        "server": ("cloudflare",),
        "cookies": ("__cf_bm", "cf_clearance", "__cflb", "_cfuvid"),
        "presence": (r"/cdn-cgi/challenge-platform/",),
        "challenge": (r"_cf_chl_opt", r"cf-chl-(?:bypass|widget)", r"<title>\s*(?:just a moment|un momento|attention required)"),
        "challenge_headers": (("cf-mitigated", "challenge"),),
    },
    "DataDome": {
        "headers": ("x-datadome", "x-dd-b", "x-datadome-cid"),
        "cookies": ("datadome",),
        "presence": (r"js\.datadome\.co", r"datadome"),
        "challenge": (r"captcha-delivery\.com", r"dd=\{\s*'rt'"),
    },
    "Akamai Bot Manager": {
        "headers": ("akamai-grn", "x-akamai-transformed", "akamai-cache-status"),
        "server": ("akamaighost", "akamainetstorage"),
        "cookies": ("_abck", "bm_sz", "ak_bmsc", "bm_sv", "bm_mi"),
        "presence": (),
        "challenge": (r"errors\.edgesuite\.net", r"reference(?:\s|&#32;)*(?:#|&#35;)\s*\d+\.[0-9a-f]+"),
    },
    "PerimeterX / HUMAN": {
        "headers": ("x-px", "x-px-block"),
        "cookies": ("_px3", "_pxvid", "_pxhd", "pxcts", "_px2", "_pxff_cc"),
        "presence": (r"_pxAppId", r"px-cdn\.net", r"perimeterx"),
        "challenge": (r"px-captcha", r"captcha\.px-cdn\.net", r"press\s*&(?:amp;)?\s*hold"),
    },
    "Imperva / Incapsula": {
        "headers": ("x-iinfo",),
        "cookies": ("visid_incap", "incap_ses", "nlbi_", "reese84"),
        "presence": (r"incapsula",),
        "challenge": (r"_Incapsula_Resource", r"incapsula incident id", r"request unsuccessful\. incapsula"),
    },
    "Kasada": {
        "headers": ("x-kpsdk-ct", "x-kpsdk-cd", "x-kpsdk-r"),
        "cookies": (),
        "presence": (r"\bKPSDK\b",),
        "challenge": (r"/ips\.js\?",),
    },
    "AWS WAF": {
        "headers": ("x-amzn-waf-action",),
        "cookies": ("aws-waf-token",),
        "presence": (r"token\.awswaf\.com",),
        "challenge": (r"AwsWafIntegration", r"awsWafCookieDomainList"),
        "challenge_headers": (("x-amzn-waf-action", "challenge"), ("x-amzn-waf-action", "captcha")),
    },
    "Sucuri": {
        "headers": ("x-sucuri-id", "x-sucuri-cache"),
        "server": ("sucuri",),
        "cookies": (),
        "presence": (),
        "challenge": (r"sucuri website firewall", r"access denied\s*-\s*sucuri"),
    },
    "Vercel": {
        "headers": ("x-vercel-mitigated",),
        "cookies": (),
        "presence": (),
        "challenge": (r"vercel security checkpoint",),
        "challenge_headers": (("x-vercel-mitigated", "challenge"),),
    },
    "DDoS-Guard": {
        "headers": (),
        "server": ("ddos-guard",),
        "cookies": ("__ddg1_", "__ddg2_", "__ddgid_", "__ddgmark_"),
        "presence": (),
        "challenge": (r"ddos-guard",),
    },
}
GENERIC_CHALLENGE = re.compile(
    r"<title>[^<]{0,80}(access denied|forbidden|are you a robot|are you human|security check|verify you are human|"
    r"verifica que eres humano|comprobación de seguridad|captcha|pardon our interruption|robot check|bot check|"
    r"request blocked|just a moment|attention required|un momento)|checking your browser|"
    r"please enable (?:js|javascript) and cookies|enable javascript and cookies to continue",
    re.IGNORECASE,
)
CAPTCHA_WIDGETS = {
    "reCAPTCHA": r"google\.com/recaptcha|g-recaptcha|grecaptcha",
    "hCaptcha": r"hcaptcha\.com|h-captcha",
    "Turnstile": r"challenges\.cloudflare\.com/turnstile|cf-turnstile",
    "GeeTest": r"geetest",
    "Arkose": r"arkoselabs|funcaptcha",
}
CDNS = {"x-amz-cf-id": "CloudFront", "x-served-by": "Fastly", "x-fastly-request-id": "Fastly", "x-azure-ref": "Azure Front Door"}
LOGIN_PATH = re.compile(
    r"/(?:login|log-in|signin|sign-in|sign_in|authwall|checkpoint|account/login|accounts/login|users/sign_in|session/new|"
    r"iniciar-sesion|acceso|auth/login|sso)(?:/|\?|$|\.)",
    re.IGNORECASE,
)

# --- Plataformas: qué son y qué suele ser mejor que el HTML ---------------------------------------------------------
PLATFORMS = (
    ("Shopify", (r"cdn\.shopify\.com", r"Shopify\.theme", r"\.myshopify\.com", r"/cdn/shop/(?:files|products|t)/"),
     ("x-shopify-stage", "x-shopid", "x-sorting-hat-shopid", "shopify-complexity-score"),
     "Tienda Shopify: su JSON público /products.json?limit=250&page=N (y /collections/<colección>/products.json) suele "
     "traer todo el catálogo sin tocar el HTML."),
    ("WooCommerce", (r"woocommerce", r"wc-block"), (),
     "WooCommerce: Store API pública en /wp-json/wc/store/v1/products?per_page=100&page=N."),
    ("WordPress", (r"/wp-content/", r"/wp-includes/", r"rel=[\"']https://api\.w\.org/"), ("x-wp-total",),
     "WordPress: API REST en /wp-json/ (p. ej. /wp-json/wp/v2/posts?per_page=100&page=N)."),
    ("Next.js", (r"__NEXT_DATA__", r"/_next/static/", r"self\.__next_f"), ("x-nextjs-cache", "x-nextjs-prerender"),
     "Next.js: los datos de la página van en __NEXT_DATA__ (Pages Router, también en /_next/data/<buildId>/<ruta>.json) o en "
     "el payload RSC (self.__next_f, App Router): ahí suele ser mejor el JSON-LD o la API que llama la página (--render)."),
    ("Nuxt", (r"__NUXT__", r"/_nuxt/", r"__NUXT_DATA__"), (),
     "Nuxt: estado en window.__NUXT__ (Nuxt 2) o __NUXT_DATA__ (Nuxt 3, formato devalue con índices)."),
    ("Gatsby", (r"___gatsby", r"/page-data/"), (), "Gatsby: cada página tiene su /page-data/<ruta>/page-data.json."),
    ("SvelteKit", (r"data-sveltekit", r"__sveltekit"), (),
     "SvelteKit: <script data-sveltekit-fetched data-url=...> trae las respuestas de su API, con la URL."),
    ("Remix", (r"__remixContext",), (), "Remix: estado en window.__remixContext."),
    ("Angular", (r"ng-version=", r"serverApp-state", r"\bng-state\b"), (), "Angular: estado en <script id=\"serverApp-state\">."),
    ("Squarespace", (r"static1\.squarespace\.com",), (), "Squarespace: muchas páginas dan JSON con ?format=json."),
    ("Wix", (r"static\.wixstatic\.com", r"wix-warmup-data"), (),
     "Wix: lo pinta el navegador; busca los datos en wix-warmup-data o en las llamadas que hace (--render)."),
    ("Magento", (r"Magento_", r"mage/cookies", r"/static/version\d+/frontend/"), (),
     "Magento 2: catálogo por GraphQL en /graphql (consultas públicas de productos)."),
    ("PrestaShop", (r"prestashop", r"/modules/ps_"), (), "PrestaShop."),
    ("Drupal", (r"Drupal\.settings", r"/sites/default/files/", r"drupal-settings-json"), ("x-drupal-cache",), "Drupal: a veces expone /jsonapi."),
    ("Algolia", (r"algolia(?:net)?\.(?:com|net)", r"algoliasearch"), (),
     "La búsqueda de la web la sirve Algolia desde el navegador: esa API es de la web, revisa sus condiciones antes de usarla."),
)
ATS = (
    ("Greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)",
     "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"),
    ("Lever", r"jobs(?:\.eu)?\.lever\.co/([A-Za-z0-9._-]+)", "https://api.lever.co/v0/postings/{slug}?mode=json"),
    ("Ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9._-]+)", "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"),
    ("Workable", r"apply\.workable\.com/([A-Za-z0-9-]+)", "https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"),
    ("Recruitee", r"([A-Za-z0-9-]+)\.recruitee\.com", "https://{slug}.recruitee.com/api/offers"),
)
ATS_IGNORED_SLUGS = {"www", "api", "embed", "assets", "static", "cdn", "jobs", "boards", "app"}

JSONLD_BORING = {"WebSite", "WebPage", "SearchAction", "BreadcrumbList", "ListItem", "ImageObject", "EntryPoint",
                 "SiteNavigationElement", "ReadAction", "PropertyValueSpecification", "CollectionPage", "Thing"}
WINDOW_ASSIGN = re.compile(r"(?:window|self|globalThis)\s*\.\s*([A-Za-z_$][\w$]*)\s*=\s*(?!=)")
INTERESTING_VAR = re.compile(r"^__\w+|(?:state|data|props|store|context|initial|preloaded|apollo|hydrat|payload|results|listing)",
                             re.IGNORECASE)
NOISE_VARS = {"dataLayer", "google_tag_manager", "gtag", "_gaq", "ga", "fbq", "_fbq", "_hsq", "Intercom", "intercomSettings",
              "hj", "_hjSettings", "optimizely", "__gtm", "uetq", "_linkedin_data_partner_ids", "clarity", "OneTrust",
              "OptanonWrapper", "__cmp", "__tcfapi", "__uspapi", "Sentry", "__SENTRY__", "newrelic", "NREUM", "__next_f", "__NEXT_P",
              "__NEXT_REDIRECT", "__cfRLUnblockHandlers", "__APP_VERSION__"}
STATE_VAR = re.compile(r"state|props|initial|preloaded|apollo|hydrat|payload|^__\w+__$", re.IGNORECASE)
NOISE_VAR = re.compile(r"^(?:webpackChunk|__webpack|__REACT|__VUE|__REDUX_DEVTOOLS|__LOADABLE|__vite|__sentry|__gtag|__cf_)", re.IGNORECASE)
PAGINATION_KEYS = {"totalpages", "total_pages", "pagecount", "page_count", "numpages", "num_pages", "lastpage", "last_page",
                   "hasnextpage", "has_next_page", "hasmore", "has_more", "nextcursor", "next_cursor", "endcursor", "nextpage",
                   "next_page", "nextpagetoken", "next_page_token", "total", "totalcount", "total_count", "totalresults",
                   "total_results", "totalitems", "total_items", "count", "next", "offset", "limit", "pagesize", "page_size",
                   "per_page", "perpage", "page", "currentpage", "current_page"}
PAGE_PARAMS = ("page", "pagina", "p", "pg", "offset", "start", "from", "cursor", "after", "skip", "pagenumber", "page_number")
NEXT_TEXT = re.compile(r"^\s*(siguiente|next|más|mas|older|›|»|>|→|load more|ver más|cargar más)\s*$", re.IGNORECASE)
LEGAL_TEXT = re.compile(
    r"(t[ée]rminos|condiciones|terms|tos\b|aviso[ -]legal|legal|privacidad|privacy|cookies|robots|api\b|developers?|"
    r"desarrolladores|partners?|afiliad|affiliate|feeds?\b|rss\b|data|datos abiertos|open data|licen[cs])",
    re.IGNORECASE,
)
ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
PRICE_TEXT = re.compile(r"(?:€|\$|£|¥|US\$|S/\.?|R\$)\s?\d[\d.,]*|\d[\d.,]*\s?(?:€|EUR|USD|GBP|£|PEN|MXN|COP|CLP|ARS)\b")


# --- HTTP -----------------------------------------------------------------------------------------------------------


@dataclass
class Response:
    url: str
    final_url: str = ""
    status: int | None = None
    headers: dict = field(default_factory=dict)
    cookies: list = field(default_factory=list)
    redirects: list = field(default_factory=list)
    body: bytes = b""
    text: str = ""
    content_type: str = ""
    elapsed_ms: int = 0
    truncated: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and self.status is not None and 200 <= self.status < 300


class _RecordRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, chain: list):
        super().__init__()
        self.chain = chain

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.chain.append([code, newurl])
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


class Client:
    """Peticiones educadas: User-Agent propio, una pausa por host entre peticiones, sin reintentos."""

    def __init__(self, user_agent: str, delay: float = 1.5, timeout: float = 20, lang: str = "es-ES,es;q=0.9,en;q=0.8"):
        self.user_agent = user_agent
        self.delay = delay
        self.timeout = timeout
        self.lang = lang
        self.jar = http.cookiejar.CookieJar()
        self.context = _ssl_context()
        self.host_delay: dict = {}
        self._last: dict = {}
        self.requests_made = 0

    def wait_turn(self, host: str) -> None:
        delay = max(self.delay, self.host_delay.get(host, 0))
        last = self._last.get(host)
        if last is not None:
            pending = delay - (time.monotonic() - last)
            if pending > 0:
                time.sleep(pending)
        self._last[host] = time.monotonic()

    def get(self, url: str, accept: str = "", max_bytes: int = MAX_BYTES) -> Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        self.wait_turn(host)
        self.requests_made += 1
        result = Response(url=url, final_url=url)
        chain: list = []
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), urllib.request.HTTPSHandler(context=self.context), _RecordRedirects(chain)
        )
        request = urllib.request.Request(url, headers={
            "User-Agent": self.user_agent,
            "Accept": accept or "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
            "Accept-Language": self.lang,
            "Accept-Encoding": "gzip, deflate",
        })
        started = time.monotonic()
        try:
            response = opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except urllib.error.URLError as exc:
            result.error = _url_error(exc)
            result.elapsed_ms = int((time.monotonic() - started) * 1000)
            return result
        except (socket.timeout, TimeoutError):
            result.error = f"Tiempo de espera agotado ({self.timeout:.0f} s)"
            return result
        except (http.client.HTTPException, ConnectionError, OSError, ValueError) as exc:
            result.error = f"{type(exc).__name__}: {exc}"[:300]
            return result
        try:
            result.status = getattr(response, "status", None) or getattr(response, "code", None)
            result.final_url = response.geturl() or url
            headers = response.headers
            result.headers = {name.lower(): ", ".join(headers.get_all(name) or []) for name in set(headers.keys())}
            raw, result.truncated = _read(response, max_bytes)
        except (socket.timeout, TimeoutError):
            result.error = f"Tiempo de espera agotado leyendo la respuesta ({self.timeout:.0f} s)"
            return result
        except (http.client.HTTPException, ConnectionError, OSError, ValueError) as exc:
            result.error = f"{type(exc).__name__} leyendo la respuesta: {exc}"[:300]
            return result
        finally:
            try:
                response.close()
            except Exception:
                pass
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
        result.redirects = chain
        result.cookies = sorted({cookie.name for cookie in self.jar if _cookie_host_matches(cookie.domain, host)})
        body = _decompress(raw, result.headers.get("content-encoding", ""), max_bytes * 4)
        if body is None:
            result.error = f"Contenido comprimido con {result.headers.get('content-encoding')} que no se puede leer sin otra librería"
            body = b""
        result.body = body
        result.content_type = result.headers.get("content-type", "").split(";")[0].strip().lower()
        result.text = _decode_text(body, result.headers.get("content-type", ""))
        return result


def _cookie_host_matches(domain: str, host: str) -> bool:
    domain = (domain or "").lstrip(".").lower()
    host = (host or "").lower()
    return bool(domain) and (host == domain or host.endswith("." + domain) or domain.endswith("." + host))


def _url_error(exc: urllib.error.URLError) -> str:
    reason = exc.reason
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
        return ("Certificado TLS que no se puede verificar. Si es Python de python.org en macOS, ejecuta «Install Certificates.command» "
                "o instala certifi; si no, el certificado de la web está mal.")
    if isinstance(reason, socket.gaierror):
        return "No se encuentra el dominio (DNS)"
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return "Tiempo de espera agotado"
    if isinstance(reason, ConnectionRefusedError):
        return "Conexión rechazada"
    return f"Error de red: {reason}"[:300]


def _read(response, limit: int) -> tuple:
    chunks, total = [], 0
    while True:
        chunk = response.read(65536)
        if not chunk:
            return b"".join(chunks), False
        chunks.append(chunk)
        total += len(chunk)
        if total >= limit:
            return b"".join(chunks)[:limit], True


def _decompress(raw: bytes, encoding: str, limit: int):
    encoding = (encoding or "").lower().strip()
    if not raw or encoding in ("", "identity"):
        return raw
    if encoding in ("gzip", "x-gzip"):
        try:
            return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw, limit)
        except zlib.error:
            return raw
    if encoding == "deflate":
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return zlib.decompressobj(wbits).decompress(raw, limit)
            except zlib.error:
                continue
        return raw
    if encoding == "br":
        try:
            import brotli  # type: ignore

            return brotli.decompress(raw)[:limit]
        except Exception:
            return None
    return raw


def _decode_text(body: bytes, content_type: str) -> str:
    charset = ""
    match = re.search(r"charset=[\"']?([\w.:-]+)", content_type or "", re.IGNORECASE)
    if match:
        charset = match.group(1)
    elif body:
        head = body[:4096].decode("ascii", errors="ignore")
        meta = re.search(r"<meta[^>]+charset=[\"']?([\w.:-]+)", head, re.IGNORECASE)
        if meta:
            charset = meta.group(1)
    for candidate in (charset, "utf-8"):
        if not candidate:
            continue
        try:
            return body.decode(candidate, errors="replace").lstrip("\ufeff")
        except LookupError:
            continue
    return body.decode("utf-8", errors="replace").lstrip("\ufeff")


# --- robots.txt (RFC 9309) -------------------------------------------------------------------------------------------


@dataclass
class RobotsGroup:
    agents: list
    rules: list = field(default_factory=list)  # [(allow, pattern)]
    crawl_delay: float | None = None


@dataclass
class Robots:
    url: str
    status: int | None = None
    error: str = ""
    groups: list = field(default_factory=list)
    sitemaps: list = field(default_factory=list)
    text: str = ""

    @property
    def mode(self) -> str:
        """`parsed`: hay reglas. `unavailable` (4xx, también 404): se puede todo. `unreachable` (5xx o sin respuesta): la RFC
        9309 pide asumir que no se permite nada."""
        if self.error or self.status is None or self.status >= 500:
            return "unreachable"
        if self.status >= 400:
            return "unavailable"
        return "parsed"


def parse_robots(text: str) -> tuple:
    groups: list = []
    sitemaps: list = []
    current = None
    collecting_agents = False
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if current is None or not collecting_agents:
                current = RobotsGroup(agents=[])
                groups.append(current)
            current.agents.append(value.lower())
            collecting_agents = True
        elif key in ("allow", "disallow"):
            if current is not None and value:
                current.rules.append((key == "allow", value))
            collecting_agents = False
        elif key == "crawl-delay":
            if current is not None:
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    pass
            collecting_agents = False
        elif key == "sitemap" and value:
            sitemaps.append(value)
    return groups, sitemaps


def rules_for(groups: list, token: str, fallback: bool = True) -> tuple:
    """(reglas, crawl_delay, ¿grupo propio?). El grupo del token exacto (sin distinguir mayúsculas ni la versión) y, si no hay
    ninguno, el de `*`. Varios grupos del mismo agente se juntan, como pide la RFC."""
    token = token.lower()
    specific = [group for group in groups if any(agent.split("/")[0].strip() == token for agent in group.agents)]
    chosen = specific or ([group for group in groups if "*" in group.agents] if fallback else [])
    rules = [rule for group in chosen for rule in group.rules]
    delay = next((group.crawl_delay for group in chosen if group.crawl_delay is not None), None)
    return rules, delay, bool(specific)


def _pattern_regex(pattern: str):
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    return re.compile("".join(".*" if part == "*" else re.escape(part) for part in re.split(r"(\*)", body)) + ("$" if anchored else ""))


def is_allowed(rules: list, path: str) -> tuple:
    """(permitido, regla que decide). Gana la regla más larga que encaja; a igual longitud, Allow. Sin reglas, permitido."""
    if path == "/robots.txt":
        return True, ""
    best = None
    for allow, pattern in rules:
        if _pattern_regex(pattern).match(path):
            if best is None or len(pattern) > len(best[1]) or (len(pattern) == len(best[1]) and allow and not best[0]):
                best = (allow, pattern)
    if best is None:
        return True, ""
    return best[0], ("Allow: " if best[0] else "Disallow: ") + best[1]


def path_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def robots_verdict(robots: Robots, bot: str, url: str) -> dict:
    path = path_of(url)
    result = {"url": robots.url, "status": robots.status, "mode": robots.mode, "error": robots.error, "sitemaps": robots.sitemaps[:10]}
    if robots.mode == "unavailable":
        result.update(allowed_for_bot=True, allowed_for_all=True, rule="", note=f"No hay robots.txt (HTTP {robots.status}): no pone límites")
        if robots.status in (401, 403):
            result["note"] += "; ojo: un 401/403 en robots.txt suele ser un antibots delante de toda la web"
        result.update(crawl_delay=None, ai_agents_blocked=[], has_own_group=False)
        return result
    if robots.mode == "unreachable":
        result.update(allowed_for_bot=False, allowed_for_all=False, rule="", crawl_delay=None, ai_agents_blocked=[], has_own_group=False,
                      note="robots.txt no responde (5xx o sin conexión): la RFC 9309 pide asumir que no se permite nada hasta que responda")
        return result
    rules, delay, own = rules_for(robots.groups, bot)
    allowed, rule = is_allowed(rules, path)
    all_rules, _, _ = rules_for(robots.groups, "*")
    allowed_all, rule_all = is_allowed(all_rules, path)
    blocked_ai = []
    for agent in AI_AGENTS:
        agent_rules, _, has_group = rules_for(robots.groups, agent, fallback=False)
        if has_group and not is_allowed(agent_rules, "/")[0]:
            blocked_ai.append(agent)
    result.update(allowed_for_bot=allowed, allowed_for_all=allowed_all, rule=rule or rule_all, crawl_delay=delay,
                  ai_agents_blocked=blocked_ai, has_own_group=own, note="")
    return result


# --- HTML -----------------------------------------------------------------------------------------------------------


class PageParser(HTMLParser):
    """Una pasada por el HTML: título, meta, enlaces, scripts, anclas, formularios, microdatos, texto visible y bloques repetidos."""

    SKIP_TEXT = {"script", "style", "noscript", "template", "svg", "title"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict = {}
        self.links: list = []
        self.scripts: list = []
        self.anchors: list = []
        self.password_inputs = 0
        self.forms = 0
        self.itemtypes: Counter = Counter()
        self.itemprops: Counter = Counter()
        self.iframes: list = []
        self.ids: set = set()
        self.text_parts: list = []
        self.noscript_parts: list = []
        self.blocks: Counter = Counter()
        self.block_samples: dict = {}  # El texto de la primera aparición de cada bloque (solo lo de dentro)
        self.block_links: set = set()  # Bloques cuya primera aparición tiene un enlace dentro
        self.block_text: Counter = Counter()  # Caracteres de texto dentro de la primera aparición de cada bloque (sin tope)
        self._open: list = []  # Pila de [etiqueta, firma si es la primera aparición de su bloque]
        self._skip: list = []
        self._script = None
        self._anchor = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = {name.lower(): (value or "") for name, value in attrs}
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if attrs.get("itemtype"):
            self.itemtypes[attrs["itemtype"].rstrip("/").rsplit("/", 1)[-1]] += 1
        if attrs.get("itemprop"):
            self.itemprops[attrs["itemprop"]] += 1
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or attrs.get("http-equiv") or "").lower()
            if key and key not in self.meta:
                self.meta[key] = attrs.get("content", "")
        elif tag == "link":
            self.links.append({"rel": attrs.get("rel", "").lower(), "type": attrs.get("type", "").lower(), "href": attrs.get("href", ""),
                               "title": attrs.get("title", "")})
        elif tag == "script":
            self._script = {"attrs": attrs, "text": []}
        elif tag == "a":
            self._anchor = {"href": attrs.get("href", ""), "rel": attrs.get("rel", "").lower(), "text": [],
                            "aria": attrs.get("aria-label", "")}
        elif tag == "input" and attrs.get("type", "").lower() == "password":
            self.password_inputs += 1
        elif tag == "form":
            self.forms += 1
        elif tag == "iframe":
            self.iframes.append(attrs.get("src", ""))
        if tag in self.SKIP_TEXT and tag not in ("script", "style"):
            self._skip.append(tag)
        if tag == "a" and attrs.get("href"):
            self.block_links.update(entry[1] for entry in self._open if entry[1])
        if tag in self.VOID or tag in ("script", "style"):
            return
        first = None
        classes = attrs.get("class", "").split()
        if classes and tag not in ("html", "body", "head"):
            signature = f"{tag}.{'.'.join(classes[:2])}"
            self.blocks[signature] += 1
            if signature not in self.block_samples:
                self.block_samples[signature] = []
                first = signature
        self._open.append([tag, first])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in self.SKIP_TEXT and tag not in ("script", "style") and self._skip and self._skip[-1] == tag:
            self._skip.pop()
        if tag in ("script", "a"):  # <script src="..."/> o <a .../>: no habrá etiqueta de cierre
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script" and self._script is not None:
            self.scripts.append({"attrs": self._script["attrs"], "text": "".join(self._script["text"])})
            self._script = None
        elif tag == "a" and self._anchor is not None:
            self._anchor["text"] = " ".join("".join(self._anchor["text"]).split())[:120]
            self.anchors.append(self._anchor)
            self._anchor = None
        if self._skip and self._skip[-1] == tag:
            self._skip.pop()
        for index in range(len(self._open) - 1, max(-1, len(self._open) - 40), -1):  # Cierra hasta su apertura (HTML mal anidado)
            if self._open[index][0] == tag:
                del self._open[index:]
                break

    def handle_data(self, data):
        if self._script is not None:
            self._script["text"].append(data)
            return
        if self._in_title:
            self.title += data
            return
        if self.cdata_elem:  # <style>
            return
        if self._anchor is not None:
            self._anchor["text"].append(data)
        if self._skip:
            if "noscript" in self._skip:
                self.noscript_parts.append(data)
            return
        self.text_parts.append(data)
        text = " ".join(ZERO_WIDTH.sub("", data).split())
        if text:
            for _, signature in self._open:
                if signature:
                    self.block_text[signature] += len(text) + 1
                    if sum(len(part) + 1 for part in self.block_samples[signature]) < 220:
                        self.block_samples[signature].append(text)

    @property
    def visible_text(self) -> str:
        return " ".join(" ".join(self.text_parts).split())


def parse_html(text: str) -> PageParser:
    parser = PageParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # HTML muy roto: lo leído hasta ahí vale
        pass
    return parser


# --- JSON: dónde están los datos ---------------------------------------------------------------------------------------


def _is_identifier(key: str) -> bool:
    return bool(re.match(r"^[A-Za-z_$][\w$]*$", key))


def preview(value, depth: int = 0):
    """Un ejemplo corto de un valor, para enseñar qué trae cada clave."""
    if isinstance(value, str):
        value = " ".join(value.split())
        return value if len(value) <= 100 else value[:97] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        if not value:
            return []
        return [f"[{len(value)} elementos]", preview(value[0], depth + 1)] if depth < 2 else f"[{len(value)} elementos]"
    if isinstance(value, dict):
        if depth >= 2:
            keys = list(value)[:8]
            return "{" + ", ".join(keys) + ("…" if len(value) > 8 else "") + "}"
        return {key: preview(item, depth + 1) for key, item in list(value.items())[:25]}
    return str(value)[:100]


def find_item_arrays(data, path: str = "$", depth: int = 0, out: list | None = None) -> list:
    """Listas de objetos parecidos (≥3, que comparten claves): suelen ser los elementos de un listado."""
    out = [] if out is None else out
    if depth > 14:
        return out
    if isinstance(data, list):
        objects = [item for item in data if isinstance(item, dict)]
        if len(objects) >= 3 and len(objects) >= 0.8 * len(data):
            counts = Counter(key for item in objects for key in item)
            common = [key for key, count in counts.most_common() if count >= 0.6 * len(objects)]
            if len(common) >= 2:
                out.append({"path": path, "count": len(data), "keys": common[:40], "score": len(objects) * min(len(common), 25),
                            "sample": preview(objects[0])})
        for index, item in enumerate(data[:3]):
            find_item_arrays(item, f"{path}[{index}]", depth + 1, out)
    elif isinstance(data, dict):
        for key, value in data.items():
            key = str(key)
            find_item_arrays(value, f"{path}.{key}" if _is_identifier(key) else f"{path}[{json.dumps(key)}]", depth + 1, out)
    return out


def top_item_arrays(data, limit: int = 5) -> list:
    arrays = sorted(find_item_arrays(data), key=lambda item: -item["score"])
    chosen = []
    for item in arrays:
        # Una lista dentro del primer elemento de otra mejor puntuada suele ser un detalle (las fotos de cada anuncio)
        if any(item["path"].startswith(other["path"] + "[") for other in chosen):
            continue
        chosen.append(item)
        if len(chosen) >= limit:
            break
    return chosen


def pagination_in_json(data, path: str = "$", depth: int = 0, out: list | None = None) -> list:
    out = [] if out is None else out
    if depth > 8 or len(out) >= 12:
        return out
    if isinstance(data, dict):
        for key, value in data.items():
            child = f"{path}.{key}" if _is_identifier(str(key)) else f"{path}[{json.dumps(str(key))}]"
            if str(key).lower().replace("-", "_") in PAGINATION_KEYS and isinstance(value, (int, float, str, bool, type(None))):
                out.append({"path": child, "value": preview(value)})
            elif isinstance(value, (dict, list)):
                pagination_in_json(value, child, depth + 1, out)
    elif isinstance(data, list):
        for index, item in enumerate(data[:2]):
            pagination_in_json(item, f"{path}[{index}]", depth + 1, out)
    return out


def jsonld_blocks(parser: PageParser) -> tuple:
    """(bloques, errores). Cada <script type="application/ld+json">, con @graph y listas aplanados."""
    blocks, errors = [], 0
    for script in parser.scripts:
        if "ld+json" not in script["attrs"].get("type", "").lower():
            continue
        raw = script["text"].strip()
        if not raw:
            continue
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            try:  # Hay webs con comas sobrantes o comentarios: se intenta lo justo
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", re.sub(r"/\*.*?\*/", "", raw, flags=re.S)), strict=False)
            except ValueError:
                errors += 1
                continue
        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                blocks.extend(node for node in item["@graph"] if isinstance(node, dict))
            elif isinstance(item, dict):
                blocks.append(item)
    return blocks, errors


def jsonld_types(data, out: Counter | None = None, depth: int = 0) -> Counter:
    out = Counter() if out is None else out
    if depth > 8:
        return out
    if isinstance(data, dict):
        kind = data.get("@type")
        for name in (kind if isinstance(kind, list) else [kind]):
            if isinstance(name, str):
                out[name.rsplit("/", 1)[-1]] += 1
        for value in data.values():
            jsonld_types(value, out, depth + 1)
    elif isinstance(data, list):
        for item in data:
            jsonld_types(item, out, depth + 1)
    return out


def flatten(data, prefix: str = "", depth: int = 0, out: dict | None = None) -> dict:
    """{"offers.price": 19.9, "brand.name": "X"}: las propiedades de una entidad, con un ejemplo de cada una."""
    out = {} if out is None else out
    if depth > 3 or len(out) > 60:
        return out
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("@context",):
                continue
            name = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                flatten(value, name, depth + 1, out)
            elif isinstance(value, list) and value and isinstance(value[0], dict):
                flatten(value[0], f"{name}[]", depth + 1, out)
            else:
                out[name] = preview(value, 2)
    return out


def jsonld_entities(blocks: list) -> list:
    """Las entidades de interés (no WebSite ni migas): tipo, cuántas y sus propiedades con un ejemplo."""
    found: dict = {}

    def visit(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, list):
            for item in node:
                visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        kind = node.get("@type")
        names = [name for name in (kind if isinstance(kind, list) else [kind]) if isinstance(name, str)]
        name = names[0].rsplit("/", 1)[-1] if names else ""
        if name == "ItemList":
            elements = node.get("itemListElement") or []
            found.setdefault("ItemList", {"type": "ItemList", "count": 0, "properties": {"itemListElement": f"[{len(elements)} elementos]"}})
            found["ItemList"]["count"] += 1
            for element in elements if isinstance(elements, list) else []:
                visit(element.get("item", element) if isinstance(element, dict) else element, depth + 1)
            return
        if name and name not in JSONLD_BORING:
            entry = found.setdefault(name, {"type": name, "count": 0, "properties": {}})
            entry["count"] += 1
            if not entry["properties"]:
                entry["properties"] = flatten(node)
        for key, value in node.items():
            if isinstance(value, (dict, list)) and key not in ("offers", "address", "geo", "brand", "aggregateRating"):
                visit(value, depth + 1)

    visit(blocks)
    return sorted(found.values(), key=lambda entry: -entry["count"])


def _decode_js_value(text: str, start: int):
    """El valor JSON que empieza en `start`: un literal ({...} o [...]) o JSON.parse("..."). None si no es JSON estricto."""
    rest = text[start:start + 20]
    decoder = json.JSONDecoder(strict=False)
    if rest.startswith("JSON.parse("):
        index = start + len("JSON.parse(")
        while index < len(text) and text[index] in " \n\t":
            index += 1
        if index < len(text) and text[index] == '"':
            try:
                literal, _ = decoder.raw_decode(text, index)
                return json.loads(literal, strict=False)
            except ValueError:
                return None
        return None
    if rest[:1] in "{[":
        try:
            value, _ = decoder.raw_decode(text, start)
            return value
        except ValueError:
            return None
    return None


def embedded_state(parser: PageParser) -> tuple:
    """(blobs, notas). Estado JSON que la página incrusta para hidratarse: suele traer los datos ya estructurados."""
    blobs, notes = [], []
    flight = 0
    for script in parser.scripts:
        attrs, text = script["attrs"], script["text"]
        kind = attrs.get("type", "").lower()
        if attrs.get("src") or "ld+json" in kind:
            continue
        if attrs.get("id") == "__NEXT_DATA__" or (kind == "application/json" and text.strip() and text.strip()[0] in "{["):
            name = attrs.get("id") or attrs.get("data-target") or ("sveltekit:" + attrs["data-url"] if attrs.get("data-url") else "") or "application/json"
            try:
                data = json.loads(text, strict=False)
            except ValueError:
                notes.append(f"<script {name}> no es JSON válido")
                continue
            if "data-sveltekit-fetched" in attrs:
                if isinstance(data, dict) and isinstance(data.get("body"), str):
                    try:
                        data = json.loads(data["body"], strict=False)
                    except ValueError:
                        pass
            if attrs.get("id") == "__NUXT_DATA__":
                notes.append("__NUXT_DATA__ (Nuxt 3) va en formato devalue: los objetos son índices de una lista")
            blobs.append({"name": name, "data": data, "bytes": len(text)})
            continue
        if kind and "javascript" not in kind and "module" not in kind and kind != "text/babel":
            continue
        flight += text.count("self.__next_f.push(")
        for match in WINDOW_ASSIGN.finditer(text):
            name = match.group(1)
            if name in NOISE_VARS or NOISE_VAR.match(name) or not INTERESTING_VAR.search(name):
                continue
            value = _decode_js_value(text, match.end())
            if value is None:
                snippet = text[match.end():match.end() + 40].split(";")[0].replace("\n", " ")
                # Solo se avisa de un literal ({...} o [...]) con nombre de estado: `window.x || []` o `true` no son datos
                if snippet.lstrip()[:1] in ("{", "[") and STATE_VAR.search(name) and len(notes) < 6:
                    notes.append(f"window.{name} existe pero no es JSON estricto ({snippet!r}…): habría que evaluarlo como JavaScript")
                continue
            if isinstance(value, (dict, list)) and value:
                blobs.append({"name": f"window.{name}", "data": value, "bytes": len(json.dumps(value, default=str))})
    if flight:
        notes.append(f"Next.js App Router: {flight} trozos de payload RSC (self.__next_f.push); los datos van dentro como texto")
    return blobs, notes


# --- Señales ----------------------------------------------------------------------------------------------------------


def detect_protection(response: Response, parser: PageParser | None, text_chars: int) -> dict:
    headers = response.headers
    server = headers.get("server", "").lower()
    cookies = [cookie.lower() for cookie in response.cookies]
    body = response.text[:300_000] if response.text else ""
    vendors, challenge_by, signals = [], [], []
    for name, rule in VENDORS.items():
        hit = []
        hit += [f"cabecera {header}" for header in rule.get("headers", ()) if header in headers]
        hit += [f"server: {value}" for value in rule.get("server", ()) if value in server]
        hit += [f"cookie {cookie}" for cookie in cookies for prefix in rule.get("cookies", ()) if cookie.startswith(prefix.lower())]
        hit += ["marca en la página" for pattern in rule.get("presence", ()) if re.search(pattern, body, re.IGNORECASE)][:1]
        challenged = [f"página de desafío ({pattern})" for pattern in rule.get("challenge", ()) if re.search(pattern, body, re.IGNORECASE)]
        challenged += [f"{header}: {value}" for header, value in rule.get("challenge_headers", ()) if value in headers.get(header, "").lower()]
        if hit or challenged:
            vendors.append(name)
            signals += [f"{name}: {item}" for item in dict.fromkeys(hit + challenged)][:4]
        if challenged:
            challenge_by.append(name)
    generic = bool(GENERIC_CHALLENGE.search(body[:20_000])) and text_chars < 1500
    captchas = [name for name, pattern in CAPTCHA_WIDGETS.items() if re.search(pattern, body, re.IGNORECASE)]
    cdns = sorted({label for header, label in CDNS.items() if header in headers})
    status = response.status or 0
    blocked = status in BLOCK_STATUSES or bool(challenge_by) or generic or (status == 503 and (bool(challenge_by) or bool(vendors) and text_chars < 1500))
    if captchas and text_chars < 1500 and status >= 400:
        blocked = True
    reason = ""
    if blocked:
        if challenge_by:
            reason = f"{', '.join(challenge_by)}: página de desafío (HTTP {status})"
        elif status in BLOCK_STATUSES:
            reason = f"HTTP {status}" + (f" con {', '.join(vendors)} delante" if vendors else "")
        elif generic:
            reason = f"página de comprobación (HTTP {status})"
        else:
            reason = f"HTTP {status} con {', '.join(vendors or captchas)}"
        limits = {name: headers[name] for name in ("retry-after", "x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset") if name in headers}
        if limits:
            reason += f" · límites que anuncia: {limits}"
    return {"vendors": vendors, "blocked": blocked, "reason": reason, "captcha_widgets": captchas, "cdns": cdns, "signals": signals}


def detect_login(response: Response, parser: PageParser | None, text_chars: int) -> str:
    final_path = urllib.parse.urlsplit(response.final_url).path + "?" + urllib.parse.urlsplit(response.final_url).query
    requested_path = urllib.parse.urlsplit(response.url).path
    if response.final_url != response.url and LOGIN_PATH.search(final_path) and not LOGIN_PATH.search(requested_path):
        return f"redirige a una página de acceso ({response.final_url[:120]})"
    if parser is not None and parser.password_inputs and text_chars < 1500:
        return "la página es un formulario de acceso (campo de contraseña y poco contenido)"
    return ""


def detect_platforms(response: Response, html: str, generator: str = "") -> list:
    """Por marcas en la página entera (en una tienda grande salen pasados los 800 KB), cabeceras propias y lo que dicen
    powered-by, x-powered-by, server o <meta name="generator">."""
    found = []
    headers = response.headers
    declared = " ".join([headers.get("powered-by", ""), headers.get("x-powered-by", ""), headers.get("server", ""),
                         headers.get("x-generator", ""), generator]).lower()
    for name, patterns, header_names, hint in PLATFORMS:
        if (any(header in headers for header in header_names) or name.lower().replace(".", "") in declared.replace(".", "")
                or any(re.search(pattern, html, re.IGNORECASE) for pattern in patterns)):
            found.append({"name": name, "hint": hint})
    return found


def detect_ats(url: str, html: str) -> list:
    found, seen = [], set()
    haystack = url + " " + html
    for name, pattern, api in ATS:
        for match in re.finditer(pattern, haystack, re.IGNORECASE):
            slug = match.group(1)
            if slug.lower() in ATS_IGNORED_SLUGS or (name, slug.lower()) in seen:
                continue
            seen.add((name, slug.lower()))
            found.append({"name": name, "slug": slug, "api": api.format(slug=slug)})
            if len(found) >= 8:
                return found
    return found


def absolute(base: str, href: str) -> str:
    try:
        return urllib.parse.urljoin(base, href.strip())
    except ValueError:
        return ""


def find_feeds(parser: PageParser, base: str) -> list:
    feeds = []
    for link in parser.links:
        if "alternate" in link["rel"].split() and any(kind in link["type"] for kind in ("rss", "atom", "feed+json", "json")):
            href = absolute(base, link["href"])
            if href and href not in [feed["url"] for feed in feeds]:
                feeds.append({"url": href, "type": link["type"], "title": link["title"][:80]})
    return feeds[:8]


API_HINT = re.compile(r"""["'`]((?:https?:)?//[^"'`\s<>]{3,200}?/(?:api|graphql|v\d+)/[^"'`\s<>]{0,200}|/(?:api|graphql)(?:/[^"'`\s<>]{0,200})?|[^"'`\s<>]{1,200}\.json(?:\?[^"'`\s<>]{0,200})?)["'`]""")
API_NOISE = re.compile(r"(manifest\.json|site\.webmanifest|/_next/static/|/static/chunks/|sentry|googletagmanager|google-analytics|"
                       r"doubleclick|facebook\.net|hotjar|segment\.(io|com)|cookielaw|onetrust|\.map$|/locales?/|i18n|translations?)", re.IGNORECASE)


def find_api_hints(html: str, base: str) -> list:
    hints = []
    for match in API_HINT.finditer(html[:2_000_000]):
        candidate = match.group(1)
        if API_NOISE.search(candidate) or candidate.startswith("//www.w3.org") or "{" in candidate:
            continue
        url = absolute(base, candidate)
        if url.startswith("http") and url not in hints:
            hints.append(url)
        if len(hints) >= 15:
            break
    return hints


def find_pagination(parser: PageParser, base: str) -> list:
    found = []
    for link in parser.links:
        if "next" in link["rel"].split():
            found.append(f'<link rel="next"> → {absolute(base, link["href"])}')
    params = Counter()
    for anchor in parser.anchors:
        href = anchor["href"]
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        url = absolute(base, href)
        if "next" in anchor["rel"].split() or NEXT_TEXT.match(anchor["text"] or anchor["aria"] or ""):
            entry = f'enlace «{anchor["text"] or anchor["aria"] or "next"}» → {url}'
            if entry not in found:
                found.append(entry)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        for name in query:
            if name.lower() in PAGE_PARAMS:
                params[name] += 1
        path = urllib.parse.urlsplit(url).path
        if re.search(r"/(?:page|pagina|p)/\d+/?$", path, re.IGNORECASE):
            params["/page/N"] += 1
    found += [f"parámetro «{name}» en {count} enlaces" for name, count in params.most_common(3)]
    return found[:8]


def find_legal_links(parser: PageParser, base: str) -> list:
    links, seen = [], set()
    for anchor in parser.anchors:
        href = anchor["href"]
        text = anchor["text"] or anchor["aria"]
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = absolute(base, href)
        tail = urllib.parse.urlsplit(url).path.lower()
        if (LEGAL_TEXT.search(text or "") or LEGAL_TEXT.search(tail)) and url not in seen:
            seen.add(url)
            links.append({"text": (text or tail)[:60], "url": url})
        if len(links) >= 15:
            break
    return links


def repeated_blocks(parser: PageParser) -> list:
    """Bloques del HTML que se repiten como tarjetas de un listado, con el texto de la primera. Primero los que tienen un
    enlace dentro (una tarjeta lleva a su ficha) y texto propio; un icono repetido no es una tarjeta."""
    blocks = []
    for signature, count in parser.blocks.most_common(150):
        if not 4 <= count <= 400:
            continue
        sample = " ".join(parser.block_samples.get(signature) or [])[:160]
        if len(sample) < 3:
            continue
        # Una tarjeta trae texto (título, precio, lugar); una barra de enlaces de una palabra, no. Y el contenedor de la tarjeta trae
        # más texto que cada una de sus partes. Puntúa: veces × log(texto dentro de la primera), doble si lleva un enlace
        score = count * math.log1p(parser.block_text.get(signature, len(sample))) * (2 if signature in parser.block_links else 1)
        blocks.append({"selector": signature, "count": count, "sample": sample, "has_link": signature in parser.block_links,
                       "score": round(score, 1)})
    blocks.sort(key=lambda block: -block["score"])
    return blocks[:8]


# --- XML: feeds y sitemaps -------------------------------------------------------------------------------------------


def _xml_root(text: str):
    try:
        from defusedxml import ElementTree as SafeTree  # type: ignore

        return SafeTree.fromstring(text)
    except ImportError:
        import xml.etree.ElementTree as ElementTree

        if re.search(r"<!ENTITY", text[:5000], re.IGNORECASE):  # Sin defusedxml no se leen entidades: pueden ser una bomba
            raise ValueError("XML con entidades: no se lee sin defusedxml")
        return ElementTree.fromstring(text)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def analyze_xml(text: str) -> dict:
    try:
        root = _xml_root(text.strip())
    except Exception as exc:
        return {"kind": "xml", "error": f"XML que no se puede leer: {type(exc).__name__}"}
    kind = _local(root.tag).lower()
    if kind == "rss" or kind == "rdf":
        items = [element for element in root.iter() if _local(element.tag) == "item"]
        ttl = next((element.text.strip() for element in root.iter() if _local(element.tag) == "ttl" and element.text), "")
        return {"kind": "rss", "items": len(items), "fields": _xml_fields(items[0]) if items else {},
                "duplicate_ids": _duplicates(items, ("guid", "link")), "ttl": ttl}
    if kind == "feed":
        entries = [element for element in root if _local(element.tag) == "entry"]
        return {"kind": "atom", "items": len(entries), "fields": _xml_fields(entries[0]) if entries else {},
                "duplicate_ids": _duplicates(entries, ("id", "link"))}
    if kind in ("urlset", "sitemapindex"):
        locs = [element.text.strip() for element in root.iter() if _local(element.tag) == "loc" and element.text]
        return {"kind": kind, "items": len(locs), "sample": locs[:8]}
    return {"kind": kind or "xml", "items": 0}


def _duplicates(entries, names) -> int:
    """Cuántos elementos repiten el id (guid/id o, si no hay, el enlace) de otro del mismo feed."""
    ids = []
    for entry in entries:
        value = ""
        for name in names:
            child = next((child for child in entry if _local(child.tag) == name), None)
            if child is not None:
                value = (child.text or child.get("href") or "").strip()
                if value:
                    break
        if value:
            ids.append(value)
    return len(ids) - len(set(ids))


def _xml_fields(element) -> dict:
    fields = {}
    for child in element:
        name = _local(child.tag)
        value = (child.text or "").strip() or ({key: value for key, value in child.attrib.items()} if child.attrib else "")
        if name not in fields:
            fields[name] = preview(value, 1)
    return fields


# --- Análisis de una URL ----------------------------------------------------------------------------------------------


@dataclass
class Context:
    client: Client
    bot: str
    out: str
    render: bool = False
    check_disallowed: bool = False
    sitemaps: bool = True
    homepages_enabled: bool = True
    robots: dict = field(default_factory=dict)
    sitemap_seen: dict = field(default_factory=dict)
    homepages: dict = field(default_factory=dict)


def origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def get_robots(ctx: Context, url: str) -> Robots:
    origin = origin_of(url)
    if origin in ctx.robots:
        return ctx.robots[origin]
    robots_url = origin + "/robots.txt"
    response = ctx.client.get(robots_url, accept="text/plain,*/*;q=0.5", max_bytes=512 * 1024)
    robots = Robots(url=robots_url, status=response.status, error=response.error if response.status is None else "")
    looks_like_rules = bool(re.search(r"^\s*(user-agent|disallow|allow|sitemap)\s*:", response.text or "", re.IGNORECASE | re.MULTILINE))
    if response.ok and ("html" not in response.content_type or looks_like_rules):
        robots.text = response.text
        robots.groups, robots.sitemaps = parse_robots(response.text)
        save(os.path.join(ctx.out, "robots"), f"{urllib.parse.urlsplit(url).hostname}.txt", robots.text)
    elif response.ok:  # Algunas webs responden 200 con su portada: es como no tener robots.txt
        robots.status = 404
    ctx.robots[origin] = robots
    host = urllib.parse.urlsplit(url).hostname or ""
    rules, delay, _ = rules_for(robots.groups, ctx.bot)
    if delay:
        ctx.client.host_delay[host] = min(delay, CRAWL_DELAY_CAP)
    return robots


def check_sitemap(ctx: Context, robots: Robots, url: str) -> dict | None:
    origin = origin_of(url)
    if not ctx.sitemaps or origin in ctx.sitemap_seen:
        return ctx.sitemap_seen.get(origin)
    ctx.sitemap_seen[origin] = None
    if not robots.sitemaps:
        return None
    sitemap_url = robots.sitemaps[0]
    response = ctx.client.get(sitemap_url, accept="application/xml,text/xml,*/*;q=0.5", max_bytes=SITEMAP_MAX_BYTES)
    if not response.ok:
        result = {"url": sitemap_url, "error": response.error or f"HTTP {response.status}"}
    else:
        body = response.body
        if sitemap_url.endswith(".gz") or body[:2] == b"\x1f\x8b":
            try:
                body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, SITEMAP_MAX_BYTES * 4)
            except zlib.error:
                pass
        text = body.decode("utf-8", errors="replace")
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text)
        kind = "sitemapindex" if "<sitemapindex" in text[:2000] else "urlset"
        result = {"url": sitemap_url, "kind": kind, "count": len(locs), "truncated": response.truncated, "sample": locs[:6],
                  "others": max(0, len(robots.sitemaps) - 1)}
    ctx.sitemap_seen[origin] = result
    return result


def homepage_links(ctx: Context, url: str, robots: Robots) -> dict | None:
    """Para una URL de API o feed (sin HTML del que sacar enlaces): la portada de esa web, una vez, para ver si enlaza sus
    condiciones, una API para desarrolladores o feeds. Respeta robots.txt."""
    origin = origin_of(url)
    if urllib.parse.urlsplit(url).path in ("", "/") or not ctx.homepages_enabled:
        return None
    if origin in ctx.homepages:
        return ctx.homepages[origin]
    home = origin + "/"
    verdict = robots_verdict(robots, ctx.bot, home)
    if verdict["mode"] == "parsed" and not verdict["allowed_for_bot"]:
        result = {"url": home, "error": "robots.txt no permite la portada"}
    else:
        response = ctx.client.get(home)
        if not response.ok:
            result = {"url": home, "error": response.error or f"HTTP {response.status}"}
        else:
            parser = parse_html(response.text) if "html" in response.content_type else None
            result = {"url": home, "legal_links": find_legal_links(parser, response.final_url) if parser else [],
                      "feeds": find_feeds(parser, response.final_url) if parser else []}
    ctx.homepages[origin] = result
    return result


def slug_for(index: int, url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    tail = re.sub(r"[^A-Za-z0-9]+", "-", (parts.path or "").strip("/"))[:40].strip("-")
    return f"{index:02d}-{parts.hostname or 'url'}" + (f"-{tail}" if tail else "")


def save(folder: str, name: str, content) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    if isinstance(content, (dict, list)):
        content = json.dumps(content, ensure_ascii=False, indent=2, default=str)
    if isinstance(content, str):
        content = content.encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(content[:MAX_ARTIFACT_BYTES])
    return path


XML_START = re.compile(r"^\s*(?:<\?xml[^>]*>\s*)?(?:<!--.*?-->\s*)*(?:<!DOCTYPE[^>]*>\s*)?<(rss|feed|urlset|sitemapindex|rdf:RDF)\b", re.IGNORECASE | re.S)
ORG_TYPES = {"Organization", "Corporation", "Person", "LocalBusiness", "OnlineStore", "Store", "NewsMediaOrganization"}


def analyze(ctx: Context, index: int, url: str) -> dict:
    folder = os.path.join(ctx.out, slug_for(index, url))
    result = {"url": url, "folder": folder, "notes": [], "files": []}
    robots = get_robots(ctx, url)
    robots_info = robots_verdict(robots, ctx.bot, url)
    result["robots"] = robots_info
    if robots_info["crawl_delay"]:
        result["notes"].append(f"robots.txt pide {robots_info['crawl_delay']:g} s entre peticiones (Crawl-delay)")
    if robots_info["ai_agents_blocked"]:
        result["notes"].append("robots.txt excluye a agentes de IA: " + ", ".join(robots_info["ai_agents_blocked"]))
    if robots_info["mode"] == "unreachable":
        result["notes"].append("robots.txt no responde: según la RFC 9309, mientras no responda no se debería rastrear esta web")
    disallowed = robots_info["mode"] == "parsed" and not robots_info["allowed_for_bot"]
    if disallowed and not ctx.check_disallowed:
        result.update(verdict="disallowed", method="—", summary=f"robots.txt no lo permite ({robots_info['rule']})")
        result["notes"].append("No se ha pedido la página. Si la persona decide usarla igualmente, repite con --check-disallowed")
        result["sitemap"] = check_sitemap(ctx, robots, url)
        return result
    result = _analyze_page(ctx, url, folder, result, robots)
    if disallowed and result.get("verdict") not in ("error",):
        found = f"{VERDICTS.get(result.get('verdict'), result.get('verdict'))}: {result.get('summary', '')}"
        result.update(verdict="disallowed", summary=f"robots.txt no lo permite ({robots_info['rule']}). Si se decide usarla igualmente → {found}")
    return result


def _analyze_page(ctx: Context, url: str, folder: str, result: dict, robots: Robots) -> dict:
    response = ctx.client.get(url)
    result["response"] = {"status": response.status, "final_url": response.final_url, "content_type": response.content_type,
                          "bytes": len(response.body), "elapsed_ms": response.elapsed_ms, "truncated": response.truncated,
                          "redirects": response.redirects, "error": response.error}
    result["files"].append(save(folder, "headers.json", {"status": response.status, "final_url": response.final_url,
                                                          "headers": response.headers, "cookies": response.cookies,
                                                          "redirects": response.redirects}))
    if response.error and response.status is None:
        result.update(verdict="error", method="—", summary=response.error)
        return result

    body_text = response.text or ""
    is_xml = bool(XML_START.match(body_text[:3000]))
    is_html = not is_xml and ("html" in response.content_type or (not response.content_type and "<html" in body_text[:3000].lower()))
    is_json = not is_xml and not is_html and bool(body_text.strip()) and ("json" in response.content_type or body_text.lstrip()[:1] in ("{", "["))
    ext = "json" if is_json else "xml" if is_xml else "html" if is_html else "txt"
    if response.body:
        result["files"].append(save(folder, f"response.{ext}", response.body))
    if response.truncated:
        result["notes"].append(f"Respuesta cortada a {MAX_BYTES // (1024 * 1024)} MB")
    parser = parse_html(body_text) if is_html else None
    text = parser.visible_text if parser else ""
    result["text_chars"] = len(text)

    protection = detect_protection(response, parser, len(text) if is_html else 10_000)
    result["protection"] = protection
    if protection["vendors"] and not protection["blocked"]:
        result["notes"].append(f"{', '.join(protection['vendors'])} delante: ahora deja pasar, pero puede bloquear con más volumen")
    if protection["captcha_widgets"] and not protection["blocked"]:
        result["notes"].append(f"Hay {', '.join(protection['captcha_widgets'])} en la página (puede ser de un formulario)")
    robots_meta = ((parser.meta.get("robots", "") if parser else "") + " " + response.headers.get("x-robots-tag", "")).strip()
    if re.search(r"noindex|nofollow|\bnone\b", robots_meta, re.IGNORECASE):
        result["notes"].append(f"Pide no indexar ({robots_meta})")
    if protection["blocked"]:
        result.update(verdict="blocked", method="—", summary=protection["reason"])
        return result
    login = detect_login(response, parser, len(text) if is_html else 10_000)
    if login:
        result.update(verdict="login", method="—", summary=login)
        return result
    if response.status and response.status >= 400:
        result.update(verdict="error", method="—", summary=f"HTTP {response.status}")
        return result

    if is_xml:
        info = analyze_xml(body_text)
        result["data"] = {"xml": info}
        if info.get("duplicate_ids"):
            result["notes"].append(f"{info['duplicate_ids']} elementos repiten el id (guid) de otro del feed: quédate con uno por id en fetch()")
        if info.get("ttl"):
            result["notes"].append(f"El feed pide no consultarlo más a menudo que cada {info['ttl']} min (<ttl>)")
        result["data"]["homepage"] = homepage_links(ctx, url, robots)
        if info.get("kind") in ("rss", "atom"):
            result.update(verdict="feed", method=f"HTTP · {info['kind'].upper()}", summary=f"Feed {info['kind'].upper()} con {info.get('items', 0)} elementos")
        elif info.get("kind") in ("urlset", "sitemapindex"):
            result.update(verdict="sitemap", method="HTTP · sitemap", summary=f"{info['kind']} con {info.get('items', 0)} URLs")
        else:
            result.update(verdict="api", method="HTTP · XML", summary=f"XML <{info.get('kind')}>" + (f" ({info['error']})" if info.get("error") else ""))
        return result
    if is_json:
        try:
            data = json.loads(body_text, strict=False)
        except ValueError:
            result.update(verdict="error", method="—", summary="Dice ser JSON pero no se puede leer")
            return result
        arrays = top_item_arrays(data)
        result["data"] = {"json_top_keys": list(data)[:30] if isinstance(data, dict) else f"lista de {len(data)}" if isinstance(data, list) else type(data).__name__,
                          "item_arrays": arrays,
                          "pagination": [f"{item['path']} = {item['value']}" for item in pagination_in_json(data)]}
        if arrays:
            result["files"].append(save(folder, "items.json", arrays))
        result["data"]["homepage"] = homepage_links(ctx, url, robots)
        best = arrays[0] if arrays else None
        result.update(verdict="api", method="HTTP · API JSON",
                      summary=f"JSON con {best['count']} elementos en {best['path']}" if best else "JSON sin una lista clara de elementos")
        return result
    if parser is None:
        result.update(verdict="error", method="—", summary=f"Contenido {response.content_type or 'desconocido'} que no es HTML, JSON ni XML")
        return result

    blocks, jsonld_errors = jsonld_blocks(parser)
    entities = jsonld_entities(blocks)
    blobs, state_notes = embedded_state(parser)
    result["notes"] += state_notes
    if jsonld_errors:
        result["notes"].append(f"{jsonld_errors} bloque(s) JSON-LD no válidos")
    state_arrays = []
    for blob in blobs:
        safe_name = re.sub(r"[^A-Za-z0-9_.:-]+", "_", blob["name"])[:60]
        result["files"].append(save(folder, f"embedded-{safe_name}.json", blob["data"]))
        for array in top_item_arrays(blob["data"], limit=3):
            state_arrays.append({"source": blob["name"], **array})
    state_arrays.sort(key=lambda item: -item["score"])
    if blocks:
        result["files"].append(save(folder, "jsonld.json", blocks))
    if state_arrays:
        result["files"].append(save(folder, "items.json", state_arrays[:6]))
    platforms = detect_platforms(response, body_text, parser.meta.get("generator", ""))
    ats = detect_ats(response.final_url, body_text)
    meta_keys = ("og:type", "og:title", "og:image", "og:description", "product:price:amount", "product:price:currency",
                 "og:price:amount", "og:price:currency", "description", "twitter:card")
    pagination = find_pagination(parser, response.final_url)
    for blob in blobs:
        pagination += [f"{blob['name']}: {item['path']} = {item['value']}" for item in pagination_in_json(blob["data"])[:4]]
    data = {
        "title": " ".join(parser.title.split())[:150],
        "jsonld": entities,
        "embedded": [{"name": blob["name"], "bytes": blob["bytes"]} for blob in blobs],
        "item_arrays": state_arrays[:6],
        "microdata": dict(parser.itemtypes.most_common(8)),
        "itemprops": dict(parser.itemprops.most_common(15)),
        "meta": {key: parser.meta[key][:120] for key in meta_keys if parser.meta.get(key)},
        "feeds": find_feeds(parser, response.final_url),
        "api_hints": find_api_hints(body_text, response.final_url),
        "pagination": pagination,
        "repeated_blocks": repeated_blocks(parser),
        "prices_in_text": len(PRICE_TEXT.findall(text)),
        "platforms": platforms,
        "ats": ats,
        "legal_links": find_legal_links(parser, response.final_url),
    }
    result["data"] = data

    interesting_ld = [entity for entity in entities if not (entity["type"] in ORG_TYPES and entity["count"] == 1)]
    spa_shell = bool({"root", "app", "__next", "__nuxt", "svelte"} & parser.ids) and len(text) < 600
    noscript = " ".join(parser.noscript_parts).lower()
    needs_js_text = bool(re.search(r"(enable|habilita|activa|activar|turn on).{0,20}javascript|javascript.{0,20}(required|necesario|requerido)", noscript))
    how = []
    if interesting_ld:
        how.append("JSON-LD " + ", ".join(f"{entity['type']}×{entity['count']}" for entity in interesting_ld[:3]))
    if state_arrays:
        how.append(f"{state_arrays[0]['source']} ({state_arrays[0]['count']} en {state_arrays[0]['path']})")
    elif blobs:
        how.append(", ".join(blob["name"] for blob in blobs[:2]))
    if how:
        result.update(verdict="structured", method="HTTP · " + " + ".join(how), summary="Datos estructurados en el HTML: " + "; ".join(how))
    elif len(text) >= 1500 and not spa_shell:
        cards = data["repeated_blocks"][0] if data["repeated_blocks"] else None
        result.update(verdict="html", method="HTTP · HTML (selectores)",
                      summary=f"HTML de servidor con {len(text)} caracteres de texto" + (f"; bloque repetido {cards['selector']} ×{cards['count']}" if cards else ""))
    else:
        reason = "estructura de aplicación vacía" if spa_shell else "pide JavaScript" if needs_js_text else f"solo {len(text)} caracteres de texto"
        result.update(verdict="js", method="Navegador (Playwright) o la API que llama la página",
                      summary=f"Parece que el contenido lo pinta el navegador ({reason})")
    if any(platform["name"] == "Shopify" for platform in platforms):
        result["notes"].append("Shopify: prueba /products.json antes que el HTML")
    if ats:
        result["notes"].append("Página de empleo en un ATS con API pública: " + ", ".join(f"{item['name']} → {item['api']}" for item in ats[:3]))
    result["sitemap"] = check_sitemap(ctx, robots, url)
    if ctx.render:
        result["render"] = render(ctx, url, folder, result)
    return result


def render(ctx: Context, url: str, folder: str, result: dict) -> dict:
    """La página renderizada por un Chromium (Playwright): texto que aparece con JavaScript y llamadas JSON que hace."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"error": "Playwright no está instalado: pip install playwright && playwright install chromium"}
    host = urllib.parse.urlsplit(url).hostname or ""
    ctx.client.wait_turn(host)
    captured, rendered = [], {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                context = browser.new_context(user_agent=ctx.client.user_agent, locale="es-ES")
                page = context.new_page()
                page.route("**/*", lambda route: route.abort() if route.request.resource_type in ("image", "media", "font") else route.continue_())
                page.on("response", lambda response: captured.append(response) if response.request.resource_type in ("xhr", "fetch") else None)
                main = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                try:  # Hay webs que nunca dejan la red quieta (sondeos, analítica): con lo cargado en 15 s basta
                    page.wait_for_load_state("networkidle", timeout=15_000)
                except PlaywrightTimeout:
                    pass
                html = page.content()
                rendered["status"] = main.status if main else None
                calls = []
                for response in captured[:60]:
                    entry = {"url": response.url, "status": response.status, "method": response.request.method,
                             "content_type": response.headers.get("content-type", "")}
                    if response.request.method == "POST" and response.request.post_data:
                        entry["post_data"] = response.request.post_data[:500]
                    if "json" in entry["content_type"]:
                        try:
                            body = response.json()
                            arrays = top_item_arrays(body, limit=2)
                            entry["item_arrays"] = [{"path": item["path"], "count": item["count"], "keys": item["keys"][:20]} for item in arrays]
                            entry["top_keys"] = list(body)[:20] if isinstance(body, dict) else f"lista de {len(body)}"
                        except Exception:
                            entry["note"] = "no se pudo leer el cuerpo"
                    calls.append(entry)
            finally:
                browser.close()
    except PlaywrightError as exc:
        message = str(exc).splitlines()[0][:300]
        if "Executable doesn't exist" in message or "playwright install" in message:
            message = "Falta el navegador de Playwright: playwright install chromium"
        return {"error": message}
    parser = parse_html(html)
    text = parser.visible_text
    save(folder, "rendered.html", html)
    json_calls = [call for call in calls if "json" in call["content_type"]]
    save(folder, "xhr.json", calls)
    rendered.update({"text_chars": len(text), "json_calls": json_calls[:15], "other_calls": len(calls) - len(json_calls)})
    protection = detect_protection(Response(url=url, final_url=url, status=rendered.get("status"), text=html), parser, len(text))
    rendered["blocked"] = protection["blocked"]
    if protection["blocked"]:
        rendered["reason"] = protection["reason"]
    elif result.get("verdict") == "js" and len(text) > max(500, result.get("text_chars", 0) * 3):
        result["notes"].append(f"Confirmado: con JavaScript aparecen {len(text)} caracteres de texto (sin él, {result.get('text_chars', 0)})")
    if json_calls:
        result["notes"].append(f"La página llama a {len(json_calls)} URL(s) que devuelven JSON: ver render.json_calls / xhr.json")
    return rendered


# --- Informe ----------------------------------------------------------------------------------------------------------


def _cell(value: str, limit: int = 90) -> str:
    value = " ".join(str(value).split()).replace("|", "\\|")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def robots_label(info: dict | None) -> str:
    if not info:
        return "—"
    if info["mode"] == "unavailable":
        return "sin robots.txt"
    if info["mode"] == "unreachable":
        return "no responde (asumir que no)"
    label = "permitido" if info["allowed_for_bot"] else f"NO ({info['rule']})"
    if info.get("crawl_delay"):
        label += f", Crawl-delay {info['crawl_delay']:g}s"
    if info.get("ai_agents_blocked"):
        label += ", excluye IA"
    return label


def protection_label(result: dict) -> str:
    protection = result.get("protection") or {}
    if protection.get("blocked"):
        return protection.get("reason", "bloqueada")
    vendors = protection.get("vendors") or []
    if vendors:
        return ", ".join(vendors) + " (deja pasar)"
    return "ninguna detectada" if protection else "—"


def data_label(result: dict) -> str:
    data = result.get("data") or {}
    parts = []
    for entity in (data.get("jsonld") or [])[:2]:
        parts.append(f"JSON-LD {entity['type']}×{entity['count']}")
    if data.get("item_arrays"):
        best = data["item_arrays"][0]
        parts.append(f"lista {best['count']} ({', '.join(best['keys'][:5])}…)")
    if data.get("feeds"):
        parts.append(f"{len(data['feeds'])} feed(s)")
    if data.get("xml"):
        parts.append(f"{data['xml'].get('kind')} ×{data['xml'].get('items', 0)}")
    if data.get("platforms"):
        parts.append(", ".join(platform["name"] for platform in data["platforms"][:2]))
    if data.get("ats"):
        parts.append(", ".join(f"{item['name']}:{item['slug']}" for item in data["ats"][:2]))
    if data.get("microdata"):
        parts.append("microdatos " + ", ".join(f"{kind}×{count}" for kind, count in list(data["microdata"].items())[:2]))
    if not parts and data.get("repeated_blocks"):
        block = data["repeated_blocks"][0]
        parts.append(f"tarjetas {block['selector']}×{block['count']}")
    return "; ".join(parts) or "—"


def write_markdown(results: list, path: str, args) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# Reconocimiento de fuentes · {now}", "",
             f"{len(results)} URL(s) · User-Agent: `{args.user_agent}` · una petición por URL, más robots.txt por web y, según el caso, "
             f"el sitemap (páginas HTML) o la portada (APIs y feeds, para ver sus condiciones)", "",
             "| # | URL | Veredicto | Cómo | Protección | robots.txt | Datos |", "|---|---|---|---|---|---|---|"]
    for index, result in enumerate(results, 1):
        lines.append("| {} | {} | {} | {} | {} | {} | {} |".format(
            index, _cell(result["url"], 60), VERDICTS.get(result.get("verdict", "error"), result.get("verdict")),
            _cell(result.get("method", "—"), 60), _cell(protection_label(result), 50), _cell(robots_label(result.get("robots")), 50),
            _cell(data_label(result), 70)))
    lines += ["", "**Veredictos:** ✅ se puede rastrear (API, feed, datos estructurados o HTML de servidor) · ⚠️ hace falta navegador "
              "o encontrar la API que llama · ⛔ protegida, pide login o robots.txt no lo permite (por defecto, fuera) · ❌ error.", ""]
    for index, result in enumerate(results, 1):
        lines += [f"## {index}. {result['url']}", "", f"**{VERDICTS.get(result.get('verdict'), result.get('verdict'))}** — {result.get('summary', '')}", ""]
        response = result.get("response")
        if response:
            final = f" → {response['final_url']}" if response["final_url"] != result["url"] else ""
            lines.append(f"- Respuesta: HTTP {response['status']} · {response['content_type'] or 'sin tipo'} · "
                         f"{response['bytes'] // 1024} KB · {response['elapsed_ms']} ms{final}")
            if response.get("redirects"):
                lines.append("- Redirecciones: " + " → ".join(f"{code} {url[:80]}" for code, url in response["redirects"][:5]))
        lines.append(f"- Protección: {protection_label(result)}")
        for signal in (result.get("protection") or {}).get("signals", [])[:6]:
            lines.append(f"  - {signal}")
        robots = result.get("robots") or {}
        lines.append(f"- robots.txt: {robots_label(robots)}" + (f" · {robots['note']}" if robots.get("note") else ""))
        data = result.get("data") or {}
        if data.get("title"):
            lines.append(f"- Título: {data['title']}")
        for platform in data.get("platforms") or []:
            lines.append(f"- Plataforma **{platform['name']}**: {platform['hint']}")
        for item in data.get("ats") or []:
            lines.append(f"- ATS **{item['name']}** ({item['slug']}): API pública {item['api']}")
        if data.get("json_top_keys"):
            lines.append(f"- Claves del JSON: {data['json_top_keys']}")
        for entity in data.get("jsonld") or []:
            props = ", ".join(f"{key}={json.dumps(value, ensure_ascii=False)[:40]}" for key, value in list(entity["properties"].items())[:14])
            lines.append(f"- JSON-LD **{entity['type']}** ×{entity['count']}: {props}")
        with_items = {array.get("source") for array in data.get("item_arrays") or []}
        blobs = data.get("embedded") or []
        shown = [blob for blob in blobs if blob["bytes"] >= 2048 or blob["name"] in with_items]
        for blob in shown:
            lines.append(f"- Estado incrustado `{blob['name']}` ({max(1, blob['bytes'] // 1024)} KB)")
        if len(blobs) > len(shown):
            lines.append(f"- Otros {len(blobs) - len(shown)} bloques JSON pequeños (configuración, analítica): ver la carpeta de la URL")
        for array in data.get("item_arrays") or []:
            origin = f"{array['source']} → " if array.get("source") else ""
            lines.append(f"- Lista candidata `{origin}{array['path']}`: {array['count']} elementos · claves: {', '.join(array['keys'][:18])}")
            lines.append(f"  - Ejemplo: `{_cell(json.dumps(array['sample'], ensure_ascii=False), 400)}`")
        if data.get("xml"):
            xml = data["xml"]
            lines.append(f"- XML `{xml.get('kind')}`: {xml.get('items', 0)} elementos" + (f" · campos: {xml.get('fields')}" if xml.get("fields") else ""))
        if data.get("microdata"):
            lines.append(f"- Microdatos: {data['microdata']} · itemprop: {list(data.get('itemprops', {}))[:12]}")
        if data.get("meta"):
            lines.append(f"- Meta: {data['meta']}")
        for feed in data.get("feeds") or []:
            lines.append(f"- Feed: {feed['url']} ({feed['type']})")
        if data.get("api_hints"):
            lines.append("- Posibles API en el código de la página: " + ", ".join(data["api_hints"][:8]))
        if data.get("repeated_blocks"):
            lines.append("- Bloques repetidos (posibles tarjetas): " + "; ".join(f"`{block['selector']}`×{block['count']} «{block['sample'][:70]}»" for block in data["repeated_blocks"][:5]))
        if data.get("prices_in_text"):
            lines.append(f"- Importes en el texto: {data['prices_in_text']}")
        if data.get("pagination"):
            lines.append("- Paginación: " + " · ".join(data["pagination"][:6]))
        if result.get("sitemap"):
            sitemap = result["sitemap"]
            if sitemap.get("error"):
                lines.append(f"- Sitemap {sitemap['url']}: {sitemap['error']}")
            else:
                lines.append(f"- Sitemap {sitemap['url']}: {sitemap['kind']} con {sitemap['count']} URLs" + (" (leído en parte)" if sitemap.get("truncated") else "")
                             + (f" · ej.: {', '.join(sitemap['sample'][:3])}" if sitemap.get("sample") else ""))
        if data.get("legal_links"):
            lines.append("- Condiciones, API y datos: " + ", ".join(f"[{link['text']}]({link['url']})" for link in data["legal_links"][:8]))
        home = data.get("homepage")
        if home:
            if home.get("error"):
                lines.append(f"- Portada ({home['url']}): {home['error']}; mira sus condiciones con un buscador o pídeselas a la persona")
            else:
                links = ", ".join(f"[{link['text']}]({link['url']})" for link in home.get("legal_links", [])[:8]) or "ninguno"
                lines.append(f"- Enlaces de la portada a condiciones, API y datos: {links}")
        rendered = result.get("render")
        if rendered:
            if rendered.get("error"):
                lines.append(f"- Render: {rendered['error']}")
            else:
                lines.append(f"- Render (Chromium): HTTP {rendered.get('status')} · {rendered.get('text_chars')} caracteres de texto"
                             + (f" · BLOQUEADO: {rendered.get('reason')}" if rendered.get("blocked") else ""))
                for call in rendered.get("json_calls", [])[:8]:
                    arrays = "; ".join(f"{item['path']} ({item['count']})" for item in call.get("item_arrays", []))
                    lines.append(f"  - {call['method']} {call['url'][:140]} → {call['status']}" + (f" · listas: {arrays}" if arrays else ""))
        for note in result.get("notes") or []:
            lines.append(f"- Nota: {note}")
        if result.get("files"):
            lines.append(f"- Archivos: `{os.path.relpath(result['folder'], os.path.dirname(path))}/`")
        lines.append("")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))


def read_urls(args) -> list:
    urls = list(args.urls or [])
    if args.file:
        with open(args.file, encoding="utf-8") as handle:
            urls += [line.strip() for line in handle if line.strip() and not line.lstrip().startswith("#")]
    clean = []
    for url in urls:
        url = url.strip().strip("<>\"'")
        if not re.match(r"^https?://", url, re.IGNORECASE):
            url = "https://" + url
        parts = urllib.parse.urlsplit(url)
        if not parts.hostname:
            print(f"Se ignora {url!r}: no es una URL", file=sys.stderr)
            continue
        if url not in clean:
            clean.append(url)
    return clean


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Reconocimiento de fuentes para un agregador (Scrape Anything)")
    parser.add_argument("urls", nargs="*", help="URLs a analizar")
    parser.add_argument("--file", help="Fichero con una URL por línea (# para comentarios)")
    parser.add_argument("--out", default="recon", help="Carpeta del informe (por defecto ./recon)")
    parser.add_argument("--bot-name", default=DEFAULT_BOT, help=f"Nombre del robot en el User-Agent y en robots.txt (por defecto {DEFAULT_BOT})")
    parser.add_argument("--contact", default="", help="URL o correo de contacto que va en el User-Agent")
    parser.add_argument("--user-agent", default="", help="User-Agent completo (si no, <bot-name>/1.0 (+contacto))")
    parser.add_argument("--delay", type=float, default=1.5, help="Segundos entre peticiones al mismo host (mínimo; manda el Crawl-delay si es mayor)")
    parser.add_argument("--timeout", type=float, default=20, help="Segundos de espera por petición")
    parser.add_argument("--lang", default="es-ES,es;q=0.9,en;q=0.8", help="Accept-Language")
    parser.add_argument("--render", action="store_true", help="Renderizar además con Playwright (si está instalado)")
    parser.add_argument("--check-disallowed", action="store_true", help="Pedir una vez también lo que robots.txt no permite (solo si la persona lo decide)")
    parser.add_argument("--no-sitemap", action="store_true", help="No mirar el sitemap de cada web")
    parser.add_argument("--no-homepage", action="store_true", help="Con APIs y feeds, no mirar la portada en busca de sus condiciones")
    args = parser.parse_args(argv)
    urls = read_urls(args)
    if not urls:
        parser.error("Faltan URLs: pásalas como argumentos o con --file")
    if not args.user_agent:
        args.user_agent = f"{args.bot_name}/{VERSION} (+{args.contact})" if args.contact else f"{args.bot_name}/{VERSION} (source check)"
    os.makedirs(args.out, exist_ok=True)
    ctx = Context(client=Client(args.user_agent, delay=max(0.0, args.delay), timeout=args.timeout, lang=args.lang),
                  bot=args.bot_name, out=args.out, render=args.render, check_disallowed=args.check_disallowed, sitemaps=not args.no_sitemap,
                  homepages_enabled=not args.no_homepage)
    results = []
    for index, url in enumerate(urls, 1):
        print(f"[{index}/{len(urls)}] {url}", file=sys.stderr, flush=True)
        try:
            result = analyze(ctx, index, url)
        except Exception as exc:  # Una URL rara no tumba el informe de las demás
            result = {"url": url, "verdict": "error", "method": "—", "summary": f"Fallo del análisis: {type(exc).__name__}: {exc}"[:300], "notes": [], "files": []}
        results.append(result)
        print(f"      {VERDICTS.get(result.get('verdict'), result.get('verdict'))} — {result.get('summary', '')}"[:220], file=sys.stderr, flush=True)
    report_json = os.path.join(args.out, "report.json")
    with open(report_json, "w", encoding="utf-8") as handle:
        json.dump({"generated_at": datetime.now().isoformat(timespec="seconds"), "user_agent": args.user_agent, "bot": args.bot_name,
                   "requests": ctx.client.requests_made, "results": results}, handle, ensure_ascii=False, indent=2, default=str)
    report_md = os.path.join(args.out, "report.md")
    write_markdown(results, report_md, args)
    counts = Counter(result.get("verdict") for result in results)
    print("\n" + " · ".join(f"{VERDICTS.get(verdict, verdict)}: {count}" for verdict, count in counts.most_common()))
    print(f"Informe: {report_md}\nDatos:   {report_json}\nPeticiones hechas: {ctx.client.requests_made}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
