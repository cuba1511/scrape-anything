"""Books to Scrape (demo): la web de prueba de toscrape.com, hecha para practicar scraping.

Enseña el caso más completo del patrón: HTML de servidor, listado paginado (catalogue/page-N.html) y ficha de cada libro
(`details`), que es donde están la categoría, el UPC y las existencias. El listado da el precio: si cambia, se vuelve a pedir la
ficha (`signature`). Su catálogo entero son 50 páginas, así que la carga completa lo ve todo (`is_exhaustive`).

Bórrala (este fichero, su línea en sources/__init__.py, tests/test_sources_demo.py y tests/fixtures/demo/) en cuanto haya
fuentes reales.
"""

import re

from .base import RawItem, SearchPage, SourceAdapter
from .parsing import absolute, attr_of, ensure_not_blocked, parse_money, slug_from_url, soup, text_of, to_int

BASE = "https://books.toscrape.com/"
RATINGS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}


def page_url(number: int) -> str:
    return f"{BASE}catalogue/page-{number}.html"


def rating_of(node) -> int | None:
    """<p class="star-rating Three"> → 3."""
    if node is None:
        return None
    return next((RATINGS[name] for name in node.get("class", []) if name in RATINGS), None)


def parse_list(html: str, url: str) -> tuple:
    """(libros, ¿hay página siguiente?) de una página del catálogo. Cada libro es un dict de texto y números (va a `raw`)."""
    page = soup(html)
    cards = page.select("article.product_pod")
    if not cards:
        ensure_not_blocked(html, "los libros del listado", url)
    books = []
    for card in cards:
        link = card.select_one("h3 a")
        href = absolute(url, link.get("href", "")) if link else ""
        books.append({
            "external_id": slug_from_url(href),
            "url": href,
            "title": (link.get("title") or text_of(link)) if link else "",  # El texto del enlace va recortado («A Light in the ...»)
            "price_text": text_of(card, "p.price_color"),
            "rating": rating_of(card.select_one("p.star-rating")),
            "image": absolute(url, attr_of(card, "img", "src")),
        })
    return books, page.select_one("li.next a") is not None


def parse_detail(html: str, url: str) -> dict:
    """Lo que añade la ficha de un libro: categoría, UPC, existencias, opiniones, descripción e imagen grande."""
    page = soup(html)
    main = page.select_one("div.product_main")
    if main is None:
        ensure_not_blocked(html, "la ficha del libro", url)
    table = {text_of(row, "th"): text_of(row, "td") for row in page.select("table.table-striped tr")}
    crumbs = [text_of(link) for link in page.select("ul.breadcrumb li a")]  # Home › Books › <categoría>
    heading = page.select_one("#product_description")
    paragraph = heading.find_next_sibling("p") if heading else None
    description = re.sub(r"\s*\.\.\.more$", "", text_of(paragraph))
    availability = table.get("Availability") or text_of(main, "p.availability")
    stock = re.search(r"\((\d+) available\)", availability)
    return {
        "title": text_of(main, "h1"),
        "price_text": text_of(main, "p.price_color"),
        "rating": rating_of(main.select_one("p.star-rating")),
        "category": crumbs[-1] if len(crumbs) >= 3 else "",
        "upc": table.get("UPC", ""),
        "availability": "In stock" if availability.lower().startswith("in stock") else availability,
        "stock": int(stock.group(1)) if stock else None,
        "reviews": to_int(table.get("Number of reviews")),
        "description": description,
        "image": absolute(url, attr_of(page, "#product_gallery img", "src")),
    }


class DemoSource(SourceAdapter):
    slug = "demo"
    name = "Books to Scrape (demo)"
    homepage = BASE
    kind = "html"
    access_note = ("Web de prueba de toscrape.com, hecha para practicar scraping: sin robots.txt ni condiciones que lo limiten "
                   "(comprobado el 27/11/2026). Bórrala cuando haya fuentes reales.")
    min_interval_hours = 24
    request_delay = 1.0
    max_pages = 2  # El rastreo periódico mira lo primero; la carga completa, las 50 páginas
    backfill_max_pages = 50
    is_exhaustive = True
    details = True
    details_per_run = 40

    def search_page(self, search, cursor):
        number = cursor or 1
        url = page_url(number)
        books, has_next = parse_list(self.http.get_text(url), url)
        return SearchPage(books, number + 1 if has_next else None)

    def item_id(self, payload):
        return payload.get("external_id") or None

    def signature(self, payload):
        return payload.get("price_text", "")  # Si cambia el precio del listado, se vuelve a pedir la ficha

    def fetch_details(self, payload):
        return {**payload, **parse_detail(self.http.get_text(payload["url"]), payload["url"])}

    def parse(self, payload):
        price, currency = parse_money(payload.get("price_text"))
        return RawItem(
            external_id=payload["external_id"],
            url=payload["url"],
            title=payload["title"],
            description=payload.get("description", ""),
            image_url=payload.get("image", ""),
            price=price,
            currency=currency or "GBP",
            category=payload.get("category", ""),
            attributes={
                "rating": payload.get("rating"),
                "availability": payload.get("availability"),
                "stock": payload.get("stock"),
                "upc": payload.get("upc"),
                "reviews": payload.get("reviews"),
            },
        )
