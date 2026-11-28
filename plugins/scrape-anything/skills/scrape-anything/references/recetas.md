# Recetas de fuentes

Código de partida para cada tipo de fuente, sobre la plantilla (`scraper/sources/base.py`, `parsing.py`). Copia la más parecida
a `scraper/sources/<slug>.py` y ajusta **solo** lo que digan las respuestas reales guardadas: rutas del JSON, selectores,
parámetros de paginación. Lo marcado `# Ajustar` sale de la página, no se adivina.

## Índice

1. [Lo común a todas](#1-lo-común-a-todas)
2. [API JSON paginada por número](#2-api-json-paginada-por-número)
3. [API JSON con cursor o desplazamiento](#3-api-json-con-cursor-o-desplazamiento)
4. [API que lo da todo de una vez](#4-api-que-lo-da-todo-de-una-vez)
5. [Feed RSS o Atom](#5-feed-rss-o-atom)
6. [HTML de servidor (listado)](#6-html-de-servidor-listado)
7. [Listado + ficha (`details`)](#7-listado--ficha-details)
8. [JSON incrustado en el HTML](#8-json-incrustado-en-el-html)
9. [JSON-LD](#9-json-ld)
10. [Se pinta con JavaScript (navegador)](#10-se-pinta-con-javascript-navegador)
11. [Varias búsquedas: categorías, ciudades, palabras clave](#11-varias-búsquedas)
12. [API con clave](#12-api-con-clave)
13. [Plataformas conocidas: Shopify, WordPress, ATS de empleo](#13-plataformas-conocidas)
14. [Elementos sin id ni página propia](#14-elementos-sin-id-ni-página-propia)
15. [Tests: la batería de contrato](#15-tests-la-batería-de-contrato)
16. [Errores típicos](#16-errores-típicos)

## 1. Lo común a todas

```python
from .base import RawItem, Search, SearchPage, SourceAdapter
from .parsing import (absolute, attr_of, dig, ensure_not_blocked, json_ld, next_data, parse_feed, parse_money,
                      script_json, slug_from_url, soup, stable_id, text_of, to_datetime, to_int)


class MiFuenteSource(SourceAdapter):
    slug = "mifuente"                 # minúsculas, números, - y _: es su id en la BD y su carpeta de fixtures
    name = "Mi Fuente"
    homepage = "https://www.mifuente.com"
    kind = "api"                      # api | feed | html | browser | manual
    access_note = "API pública documentada en /developers; robots.txt permite /api/ (leído el 27/11/2026). Pide citar y enlazar."
    min_interval_hours = 6            # Lo que pidan su Crawl-delay o sus condiciones, o algo razonable (≥ 1)
    request_delay = 1.5               # Segundos entre peticiones (≥ 0,5; más si robots.txt pide Crawl-delay)
    max_pages = 3                     # Por búsqueda en el rastreo periódico (para antes si ya lo tenía)
    backfill_max_pages = 0            # > 0 si admite carga completa (`manage.py backfill`)
    is_exhaustive = False             # True solo si la carga completa ve TODO lo que publica (permite retirar lo que desaparece)
```

- `parse(payload)` no toca la red y devuelve `RawItem(external_id, url, title, description, image_url, price, currency, location,
  category, tags, published_at, expires_at, attributes)`. `external_id` estable (el id de la fuente; si no tiene, el slug de la
  URL); `url` absoluta a la ficha original; `attributes` solo con claves de `catalog/schema.py` (la batería lo comprueba).
- Los payloads son dicts de texto y números (van tal cual a `Appearance.raw`, para `manage.py reparse`).
- Precios: `parse_money("1.250 €")` → `(Decimal("1250"), "EUR")`; si la fuente escribe `1,250.50`, pásale `decimal="."`.
- Fechas: `to_datetime(...)` entiende ISO, RFC 2822 (feeds) y timestamps; un formato propio («27/11/2026») se parsea a mano con
  zona horaria.
- Si falta lo que se buscaba en una página: `ensure_not_blocked(html, "los anuncios", url)` → `SourceBlocked` si es una página de
  comprobación, `SourceError` («¿ha cambiado la página?») si no.
- Datos personales: de un particular no se guardan nombre, teléfono ni correo aunque la página los traiga.
- Límites al guardar: `title` 300 caracteres, campos propios de texto 500, etiquetas 60. Si el dato principal es un texto largo
  (una cita, una reseña), ponlo entero en `description` y el principio en `title` (y `"description"` en `CORE_FIELDS`).
- Construir un enlace o un dato con lo que da la fuente (la URL de un autor a partir de su `slug`) no es inventar, si lo compruebas
  contra la web (por ejemplo, con el `href` de la página guardada).

## 2. API JSON paginada por número

```python
API = "https://api.mifuente.com/v1/items"
PAGE_SIZE = 50


class MiFuenteSource(SourceAdapter):
    ...
    max_pages = 5
    backfill_max_pages = 200

    def search_page(self, search, cursor):
        page = cursor or 1
        body = self.http.get_json(API, params={"page": page, "per_page": PAGE_SIZE, "sort": "newest"})  # Ajustar
        items = body.get("data") or []                                                                  # Ajustar
        last = page >= (body.get("meta", {}).get("total_pages") or page)                               # Ajustar: lo que diga la API
        return SearchPage(items, None if (last or not items) else page + 1)

    def parse(self, payload):
        price, currency = parse_money(payload.get("price"), default_currency="EUR")
        return RawItem(
            external_id=str(payload["id"]),
            url=payload["url"],
            title=payload["title"],
            description=payload.get("description_html", ""),
            image_url=payload.get("image", ""),
            price=price,
            currency=payload.get("currency") or currency,
            location=payload.get("city", ""),
            published_at=to_datetime(payload.get("created_at")),
            attributes={"rooms": payload.get("rooms")},   # Claves de catalog/schema.py
        )
```

El final lo dice la API (`total_pages`, `has_next`, `next`), no el tamaño de la página: JobRadar cortó una carga porque una página
traía 19 en vez de 20.

## 3. API JSON con cursor o desplazamiento

```python
    def search_page(self, search, cursor):
        params = {"limit": 100, **({"cursor": cursor} if cursor else {})}
        body = self.http.get_json(API, params=params)
        items = body.get("jobs") or []
        return SearchPage(items, (body.get("nextCursor") or None) if items else None)   # Sin cursor siguiente: fin

    # Con desplazamiento: cursor = offset
    def search_page(self, search, cursor):
        offset = cursor or 0
        body = self.http.get_json(API, params={"offset": offset, "limit": 100})
        items = body.get("results") or []
        return SearchPage(items, offset + len(items) if offset + len(items) < body.get("total", 0) else None)
```

## 4. API que lo da todo de una vez

```python
    def fetch(self):                       # Sin search_page: la base no pagina
        return iter(self.http.get_json(API).get("items") or [])
```

## 5. Feed RSS o Atom

```python
FEED = "https://www.mifuente.com/feed.rss"


class MiFeedSource(SourceAdapter):
    kind = "feed"
    ...

    def fetch(self):
        items = parse_feed(self.http.get_text(FEED))
        if not items:
            raise SourceError("El feed viene vacío: ¿ha cambiado de dirección o de formato?")   # from .base import SourceError
        seen = set()
        for item in items:   # Hay feeds que repiten el guid (la misma oferta para dos países): uno por id
            key = item.get("guid") or item.get("id") or item.get("link")
            if key not in seen:
                seen.add(key)
                yield item

    def parse(self, payload):
        return RawItem(
            external_id=payload.get("guid") or payload.get("id") or payload["link"],
            url=payload["link"],
            title=payload["title"],
            description=payload.get("description") or payload.get("summary") or payload.get("content", ""),
            image_url=payload.get("image") or payload.get("enclosure", ""),
            category=(payload.get("categories") or [""])[0],
            tags=payload.get("categories") or [],
            published_at=to_datetime(payload.get("pubDate") or payload.get("published") or payload.get("updated")),
        )
```

`parse_feed` usa defusedxml (XML de fuera) y devuelve cada `<item>`/`<entry>` como dict: `title`, `link`, `guid`/`id`,
`pubDate`/`updated`, `description`/`summary`, `categories`, `image` (media:content), `enclosure`. El reconocimiento avisa si el feed
repite ids y de su `<ttl>` (minutos entre consultas que pide: `min_interval_hours` no debería ser menor). Un feed suele traer solo
lo último: no es exhaustivo.

## 6. HTML de servidor (listado)

```python
BASE = "https://www.mifuente.com"


def search_url(page: int) -> str:
    return f"{BASE}/listado?orden=recientes&pagina={page}"          # Ajustar: el orden «más recientes» sale de la página


def parse_list(html: str, url: str) -> tuple:
    page = soup(html)
    cards = page.select("article.card")                               # Ajustar
    if not cards:
        ensure_not_blocked(html, "los elementos del listado", url)
    items = []
    for card in cards:
        href = absolute(url, attr_of(card, "a.card-link", "href"))   # Ajustar
        items.append({
            "external_id": slug_from_url(href),
            "url": href,
            "title": text_of(card, "h2"),                             # Ajustar
            "price_text": text_of(card, ".price"),
            "place": text_of(card, ".location"),
        })
    has_next = page.select_one("a[rel=next], li.next a") is not None   # Ajustar
    return items, has_next


class MiWebSource(SourceAdapter):
    kind = "html"
    ...

    def search_page(self, search, cursor):
        number = cursor or 1
        url = search_url(number)
        items, has_next = parse_list(self.http.get_text(url), url)
        return SearchPage(items, number + 1 if has_next else None)

    def item_id(self, payload):
        return payload.get("external_id") or None

    def parse(self, payload):
        price, currency = parse_money(payload.get("price_text"), default_currency="EUR")
        return RawItem(external_id=payload["external_id"], url=payload["url"], title=payload["title"], price=price,
                       currency=currency, location=payload.get("place", ""))
```

`self.http.get_text` ya corrige la codificación cuando la web no la dice en la cabecera («£» → «Â£»). Si una web que no reconoce
una búsqueda te lleva a su portada o a todo el catálogo en vez de dar un 404, compruébalo en la primera página y lanza
`SourceError`: si no, guardarías otra cosa.

## 7. Listado + ficha (`details`)

Cuando el listado no trae todo. La ficha se pide solo para lo nuevo o lo que ha cambiado en el listado (`signature`, p. ej. el
precio); lo ya guardado igual solo se marca como visto. Como mucho `details_per_run` fichas por rastreo periódico (el resto, en el
siguiente). Ejemplo completo y probado: `scraper/sources/demo.py` de la plantilla.

```python
class MiPortalSource(SourceAdapter):
    kind = "html"
    details = True
    details_per_run = 60

    def search_page(self, search, cursor): ...           # Como la receta 6: payloads con external_id, url, title, price_text

    def item_id(self, payload):
        return payload.get("external_id") or None        # El del listado: parse() aún no tiene la ficha

    def signature(self, payload):
        return payload.get("price_text", "")             # Si cambia, se vuelve a pedir la ficha

    def fetch_details(self, payload):
        html = self.http.get_text(payload["url"])
        return {**payload, **parse_detail(html, payload["url"])}   # parse_detail: función pura, como parse_list

    def parse(self, payload): ...                        # Lee el payload ya completado con la ficha
```

Una ficha que da 404 (retirada entre el listado y la ficha) se cuenta como no válida y el rastreo sigue; un bloqueo en una ficha
para todo el rastreo y pausa la fuente.

## 8. JSON incrustado en el HTML

Más estable que los selectores: lo genera el servidor con los datos ya estructurados. El reconocimiento dice cuál hay y en qué ruta
está la lista (`items.json`).

```python
    def search_page(self, search, cursor):
        page = cursor or 1
        url = f"{BASE}/buscar?pagina={page}"
        html = self.http.get_text(url)
        data = next_data(html, url)                                         # <script id="__NEXT_DATA__">
        # data = script_json(html, "__initial_props__", url)                # <script id="..." type="application/json">
        # data = embedded_json(html, "__INITIAL_STATE__")                   # window.X = {...} o JSON.parse("...")
        # data = js_literal(html, "search_all_data")                        # var x = [...]
        results = dig(data, "props", "pageProps", "search", "results", default=None)   # Ajustar: la ruta de items.json
        if results is None:
            ensure_not_blocked(html, "los resultados en __NEXT_DATA__", url)
        total_pages = dig(data, "props", "pageProps", "search", "totalPages", default=page)
        return SearchPage(results, page + 1 if page < total_pages and results else None)
```

Las webs con Next.js (Pages Router) suelen servir lo mismo en `/_next/data/<buildId>/<ruta>.json`; el `buildId` está en
`__NEXT_DATA__` y cambia con cada despliegue de la web, así que pedir la página entera es más robusto.

## 9. JSON-LD

```python
    def fetch_details(self, payload):
        html = self.http.get_text(payload["url"])
        product = (json_ld(html, "Product") or [None])[0]
        if product is None:
            ensure_not_blocked(html, "el JSON-LD Product", payload["url"])
        offer = product.get("offers") or {}
        offer = offer[0] if isinstance(offer, list) else offer
        return {**payload, "title": product.get("name"), "price": offer.get("price"), "currency": offer.get("priceCurrency"),
                "brand": dig(product, "brand", "name", default=""), "image": (product.get("image") or [""])[0]
                if isinstance(product.get("image"), list) else product.get("image", "")}
```

## 10. Se pinta con JavaScript (navegador)

Antes de usar el navegador, mira las llamadas JSON que hace la página (`recon.py --render`, sección «Render»): pedir esa API
directamente con `self.http` es más rápido, más barato y más estable (receta 2 o 3). Si no hay más remedio:

```python
class MiSpaSource(SourceAdapter):
    kind = "browser"                  # Necesita requirements-browser.txt y `playwright install chromium`
    request_delay = 3
    min_interval_hours = 12

    def search_page(self, search, cursor):
        page = cursor or 1
        url = f"{BASE}/listado?page={page}"
        bodies = self.browser.get_json_responses(url, match="/api/search")      # Las respuestas JSON que pide la página
        items = [item for body in bodies for item in (body.get("results") or [])]
        # o, si los datos solo están en el DOM:
        # html = self.browser.get_html(url, wait_for="article.card"); items, has_next = parse_list(html, url)
        return SearchPage(items, page + 1 if items else None)
```

`BrowserClient` aplica las mismas reglas que `SourceHttp` (User-Agent propio, pausa, un desafío o un login es un «no») y no hace
nada para esconderse: sirve para pintar páginas, no para saltar protecciones. La batería de contrato no prueba los bloqueos de
estas fuentes (no usan `SourceHttp`); guarda la página pintada con `capture_page --browser` y testea `parse_list`.

## 11. Varias búsquedas

```python
CATEGORIES = ("pisos", "casas", "locales")


class MiPortalSource(SourceAdapter):
    def searches(self):
        return [Search(category, {"category": category}) for category in CATEGORIES]

    def search_page(self, search, cursor):
        page = cursor or 1
        body = self.http.get_json(API, params={"category": search.params["category"], "page": page})
        ...
```

Cada búsqueda se recorre por separado y con el mismo tope de páginas. Una fuente que solo responde a palabras clave no es
exhaustiva (`is_exhaustive = False`): lo que no sale puede ser que ya no se busca.

## 12. API con clave

```python
class MiApiSource(SourceAdapter):
    required_settings = ("MIAPI_KEY",)                       # En config/settings.py: MIAPI_KEY = os.environ.get("MIAPI_KEY", "")
    setup_hint = "Pide una clave gratuita en https://mifuente.com/developers y ponla en .env como MIAPI_KEY."

    def __init__(self, http=None, browser=None):
        super().__init__(http, browser)
        self.http.session.headers["Authorization"] = f"Bearer {settings.MIAPI_KEY}"   # from django.conf import settings
```

Sin la clave, la fuente sale «Sin configurar» en el panel y no se rastrea. Añade la variable a `.env.example` (vacía) y nunca la
metas en el código ni en los fixtures.

## 13. Plataformas conocidas

- **Shopify** (`/products.json`, público en casi todas las tiendas):
  ```python
      def search_page(self, search, cursor):
          page = cursor or 1
          products = self.http.get_json(f"{BASE}/products.json", params={"limit": 250, "page": page}).get("products") or []
          return SearchPage(products, page + 1 if len(products) == 250 else None)
      # parse: id, title, handle → f"{BASE}/products/{handle}", variants[0].price, images[0].src, vendor, product_type, tags
  ```
- **WordPress** (`/wp-json/wp/v2/posts?per_page=100&page=N`; la cabecera `X-WP-TotalPages` dice cuántas hay) y **WooCommerce**
  (`/wp-json/wc/store/v1/products?per_page=100&page=N`, precios en céntimos en `prices.price` con `prices.currency_minor_unit`).
- **Páginas de empleo** (las usa JobRadar, sin clave):
  - Greenhouse: `https://boards-api.greenhouse.io/v1/boards/<empresa>/jobs?content=true` → `jobs[]` (`id`, `title`,
    `absolute_url`, `location.name`, `updated_at`, `content` con HTML escapado: `html.unescape`).
  - Lever: `https://api.lever.co/v0/postings/<empresa>?mode=json` → lista (`id`, `text`, `hostedUrl`, `categories.location`,
    `createdAt` en ms, `descriptionPlain`).
  - Ashby: `https://api.ashbyhq.com/posting-api/job-board/<empresa>?includeCompensation=true` → `jobs[]`.
  - Workable: `https://apply.workable.com/api/v1/widget/accounts/<empresa>?details=true` → `jobs[]`.
  - Recruitee: `https://<empresa>.recruitee.com/api/offers` → `offers[]`.
  Varias empresas en una fuente: `searches()` con una `Search` por empresa.

## 14. Elementos sin id ni página propia

Hay fuentes cuyos elementos no tienen id ni ficha: una cita, una fila de una tabla, un evento listado en una agenda. Entonces:

```python
    def parse(self, payload):
        return RawItem(
            external_id=stable_id(payload["author"], payload["text"]),   # Lo que lo identifica, normalizado y resumido: estable
            url=payload["page_url"],                                     # La página donde sale (la del listado), absoluta
            title=payload["text"][:300],
            description=payload["text"],                                 # Entero aquí si puede pasar de 300 caracteres
            tags=payload.get("tags", []),
            attributes={"author": payload["author"]},
        )
```

`stable_id(*partes)` quita mayúsculas, tildes y signos antes de resumir, así que «“Hola.”» y «hola» dan el mismo id. No uses la
posición en la página ni la fecha de hoy: cambian en cada rastreo y todo saldría nuevo cada vez. Si dos fuentes dan lo mismo, el
mismo `stable_id` en `dedup_key` (o las mismas partes con `key_text`) los junta.

## 15. Tests: la batería de contrato

```python
"""Mi Fuente con sus respuestas reales guardadas (scraper/tests/fixtures/mifuente/)."""

from django.test import SimpleTestCase, TestCase

from scraper.sources.mifuente import MiFuenteSource, parse_list

from .contract import SourceContract
from .fakes import FIXTURES


class MiFuenteContract(SourceContract, TestCase):
    adapter_class = MiFuenteSource
    pages = {
        "https://api.mifuente.com/v1/items?page=1&per_page=50&sort=newest": "items-page-1.json",   # URL exacta, con parámetros
    }
    expected = "items-page-1"     # crea fixtures/mifuente/items-page-1.expected.json la primera vez: revísalo campo a campo
    min_items = 20
    # limit = 2                   # con details: cuántos (una ficha guardada por cada uno, también en `pages`)
    # max_pages = 2               # si guardaste también la página 2


class MiFuenteParsingTests(SimpleTestCase):
    def test_ultima_pagina(self): ...
    def test_elemento_sin_precio(self): ...
```

Qué comprueba la batería: registro y metadatos (`access_note`, intervalo y pausa conservadores), que `fetch` solo pide páginas
guardadas (si pide otra, el error dice cuál falta), que cada elemento tiene id, enlace absoluto, título y solo atributos del
esquema, que da exactamente lo esperado, que las páginas de bloqueo reales (Cloudflare 403, DataDome 403, comprobación con 200)
son un «no» y que todo se guarda en el catálogo dos veces sin duplicar. Para regenerar lo esperado tras un cambio a propósito:
`UPDATE_EXPECTED=1 .venv/bin/python manage.py test scraper.tests.test_sources_<slug>` y revisa el diff.

La URL exacta con parámetros es la que construye `requests` (`params` en el orden en que los pasas): si el error dice «Falta la
página guardada de …», copia esa URL a `pages`.

**Muchos elementos por página** (un feed de 100, una API de 250): `limit = 10` en la batería. Lo esperado queda en un fichero que
se puede revisar de verdad, y los casos raros (sin precio, ids repetidos, otra moneda) van a tests propios.

**Fixtures comprimidos**: `capture_page` guarda con gzip lo que pasa de 200 KB (`items.json.gz`); en `pages` va ese nombre.

**El final de la paginación**: guarda la última página si se puede llegar a ella con una petición. Si no (son muchas, o el límite
de peticiones no da), pruébalo con una página guardada modificada en un test propio: quitando el enlace «siguiente» del HTML o
poniendo `has_next: false` en el JSON.

```python
    def test_ultima_pagina(self):
        html = read("page-2.html").replace('<li class="next">', '<li class="no-next">')
        items, has_next = parse_list(html, PAGE_2_URL)
        self.assertTrue(items)
        self.assertFalse(has_next)
```

**Duplicados entre fuentes**: la batería prueba cada fuente sola. Si dos fuentes se solapan, un test con las respuestas guardadas
de las dos comprueba que `dedup_key` las junta:

```python
from catalog import ingest
from catalog.models import Item
from scraper import crawl
from scraper.models import Source
from scraper.sources import Walk


class DosFuentesTests(TestCase):
    def test_lo_mismo_en_las_dos_fuentes_sale_una_vez(self):
        crawl.sync_sources()
        for adapter_class, pages in ((WebSource, WebContract.pages), (ApiSource, ApiContract.pages)):
            adapter = adapter_class(http=fixture_http(adapter_class.slug, pages))
            adapter.walk = Walk(max_pages=1)
            source = Source.objects.get(slug=adapter_class.slug)
            for payload in adapter.fetch():
                ingest.ingest(source, adapter.parse(payload), ingest.IngestStats(), payload)
        self.assertEqual(Item.objects.count(), 10)                              # Las mismas 10 en las dos
        self.assertTrue(all(item.appearances.count() == 2 for item in Item.objects.all()))
```

(`fixture_http` está en `scraper/tests/fakes.py`; las clases de contrato, en los tests de cada fuente.)

Los comandos van con el Python del proyecto: `UPDATE_EXPECTED=1 .venv/bin/python manage.py test scraper.tests.test_sources_<slug>`.

## 16. Errores típicos

| Síntoma | Causa probable |
|---|---|
| «Falta la página guardada de https://…» en el test | `pages` no tiene esa URL exacta (parámetros en otro orden, barra final) |
| Muchos «no válidos: falta enlace válido» | URLs relativas: usa `absolute(url, href)` |
| Todo nuevo en cada rastreo | `external_id` inestable (posición, fecha): usa el id de la fuente, el slug de la URL o `stable_id(...)` |
| «command not found: python» | En el proyecto: `.venv/bin/python manage.py ...` o `make dry/scrape/capture` |
| El título sale cortado | `title` se guarda con 300 caracteres como mucho: el texto entero va en `description` |
| El rastreo nunca para de pasar páginas | `next` no llega a None: la API dice el final con otro campo |
| Precio ×1000 o ÷1000 | Separador decimal de la fuente: `parse_money(texto, decimal=".")` o `","` |
| «Da campos que no están en catalog/schema.py» | Claves de `attributes` que no están en `FIELDS` (añádelas o quítalas) |
| `SourceBlocked` en la primera petición | La web no quiere robots ahí: vuelve al reconocimiento, no lo rodees |
