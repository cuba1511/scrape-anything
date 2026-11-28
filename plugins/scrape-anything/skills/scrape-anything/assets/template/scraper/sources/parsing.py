"""Ayudantes para leer lo que dan las fuentes. Funciones puras: página o JSON → datos, sin red (testeables sin nada más).

Orden de preferencia al leer una web, de lo más estable a lo menos:
1. Una API JSON o un feed (RSS/Atom) públicos.
2. JSON incrustado en el HTML: `next_data` (__NEXT_DATA__), `script_json` (<script id=... type="application/json">),
   `embedded_json` (window.X = JSON.parse("...")), `js_literal` (var x = {...}), `json_ld` (schema.org).
3. HTML de servidor con selectores CSS (`soup`, `text_of`, `attr_of`).

Si una página no trae lo que se espera, distingue bloqueo de página cambiada: `ensure_not_blocked(html)` lanza SourceBlocked si es
una página de comprobación; si no, lanza SourceError («¿ha cambiado la página?»), que se cuenta como fallo de la fuente.
"""

import hashlib
import json
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from defusedxml import ElementTree

from catalog.normalize import (  # noqa: F401  (se reexportan para las fuentes)
    clean_text,
    html_to_text,
    key_text,
    parse_money,
    parse_number,
    to_bool,
    to_datetime,
    to_float,
    to_int,
    to_list,
    unique,
)

from .base import BLOCK_MARKERS, BLOCK_TITLE, SourceBlocked, SourceError


def looks_blocked(html: str) -> bool:
    """¿Es una página de comprobación antibots en vez de la que pedimos?"""
    head = (html or "")[:6000]
    return bool(BLOCK_TITLE.search(head)) or (len(html or "") < 100_000 and bool(BLOCK_MARKERS.search(html or "")))


def ensure_not_blocked(html: str, what: str, url: str = "") -> None:
    """Para cuando falta lo que se buscaba: bloqueo (SourceBlocked) o página cambiada (SourceError)."""
    if looks_blocked(html):
        raise SourceBlocked(f"Página de comprobación en vez de {what} ({url})")
    raise SourceError(f"No encuentro {what} en {url or 'la página'}: ¿ha cambiado la página?")


# --- JSON incrustado ------------------------------------------------------------------------------------------------------


def script_json(html: str, element_id: str, url: str = "") -> object:
    """El JSON de un <script id="..."> (p. ej. type="application/json"), o el error de `ensure_not_blocked`."""
    match = re.search(rf"<script[^>]*\bid=[\"']{re.escape(element_id)}[\"'][^>]*>(.*?)</script>", html or "", re.S | re.IGNORECASE)
    if match:
        try:
            return json.loads(match.group(1), strict=False)
        except ValueError:
            pass
    ensure_not_blocked(html, f"el script {element_id}", url)


def next_data(html: str, url: str = "") -> dict:
    """__NEXT_DATA__ de una web hecha con Next.js (Pages Router): los datos de la página suelen estar en props.pageProps."""
    return script_json(html, "__NEXT_DATA__", url)


def embedded_json(html: str, var: str) -> object | None:
    """`window.<var> = JSON.parse("...")` (Habitaclia, Milanuncios) o `window.<var> = {...}`. None si no está o no es JSON."""
    match = re.search(r"(?:window\.)?" + re.escape(var) + r"\s*=\s*", html or "")
    if not match:
        return None
    rest = html[match.end():]
    decoder = json.JSONDecoder(strict=False)
    try:
        if rest.startswith("JSON.parse("):
            literal, _ = decoder.raw_decode(rest, len("JSON.parse("))
            return json.loads(literal, strict=False)
        if rest[:1] in ("{", "["):
            value, _ = decoder.raw_decode(rest)
            return value
    except ValueError:
        return None
    return None


def js_literal(html: str, declaration: str) -> object | None:
    """Lista u objeto JSON asignado a una variable de JavaScript: `var search_all_data=[...]` (Nexo). Se decodifica justo lo que
    ocupa el valor, así que un texto con "];" dentro no lo corta. None si no está."""
    match = re.search(rf"\b{re.escape(declaration)}\s*=\s*(?=[\[{{])", html or "")
    if not match:
        return None
    try:
        value, _ = json.JSONDecoder(strict=False).raw_decode(html, match.end())
    except ValueError:
        return None
    return value


def json_ld(html: str, kind: str | None = None) -> list:
    """Los objetos JSON-LD (schema.org) de la página, con @graph y listas aplanados. Con `kind`, solo los de ese @type."""
    found = []
    for raw in re.findall(r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", html or "", re.S | re.IGNORECASE):
        try:
            data = json.loads(raw.strip(), strict=False)
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                found.extend(node for node in item["@graph"] if isinstance(node, dict))
            elif isinstance(item, dict):
                found.append(item)
    if kind is None:
        return found
    return [item for item in found if kind in (item.get("@type") if isinstance(item.get("@type"), list) else [item.get("@type")])]


def dig(data, *path, default=None):
    """data["a"][0]["b"] sin romperse: dig(data, "a", 0, "b")."""
    current = data
    for key in path:
        try:
            current = current[key]
        except (KeyError, IndexError, TypeError):
            return default
    return default if current is None else current


# --- Feeds ------------------------------------------------------------------------------------------------------------------


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def parse_feed(xml: str) -> list[dict]:
    """Los elementos de un RSS o un Atom como dicts (title, link, guid/id, pubDate/updated, description/summary, category...).
    El XML viene de fuera: defusedxml rechaza las entidades peligrosas."""
    try:
        root = ElementTree.fromstring((xml or "").strip().encode("utf-8"))
    except ElementTree.ParseError as exc:
        raise SourceError("El feed no es XML válido") from exc
    items = []
    entries = [element for element in root.iter() if _local(element.tag) in ("item", "entry")]
    for entry in entries:
        payload: dict = {}
        for child in entry:
            name = _local(child.tag)
            if name == "link" and child.get("href"):  # Atom
                if child.get("rel", "alternate") == "alternate":
                    payload["link"] = child.get("href")
                continue
            if name in ("content", "thumbnail") and child.get("url"):  # media:content, media:thumbnail
                payload.setdefault("image", child.get("url"))
                continue
            if name == "enclosure" and child.get("url"):
                payload.setdefault("enclosure", child.get("url"))
                continue
            text = (child.text or "").strip()
            if name == "category":
                payload.setdefault("categories", []).append(text or child.get("term", ""))
            elif text:
                payload.setdefault(name, text)
        items.append(payload)
    return items


# --- HTML ---------------------------------------------------------------------------------------------------------------------


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "html.parser")


def text_of(node, selector: str | None = None, default: str = "") -> str:
    """El texto (limpio) de `node` o del primer elemento que encaje con `selector` dentro de él."""
    target = node.select_one(selector) if (node is not None and selector) else node
    if target is None:
        return default
    return clean_text(target.get_text(" ")) or default


def attr_of(node, selector: str | None, name: str, default: str = "") -> str:
    target = node.select_one(selector) if (node is not None and selector) else node
    if target is None:
        return default
    value = target.get(name)
    if isinstance(value, list):
        value = " ".join(value)
    return (value or default).strip() if isinstance(value, str) else default


def absolute(base: str, href: str) -> str:
    return urljoin(base, (href or "").strip()) if href else ""


def stable_id(*parts) -> str:
    """Un id estable para elementos que la fuente no identifica ni tienen página propia (una cita, una fila de una tabla): los
    campos que lo identifican, normalizados (sin mayúsculas, tildes ni signos) y resumidos. stable_id(autor, texto) → "3f2a9c..."."""
    return hashlib.sha1("|".join(key_text(part) for part in parts).encode("utf-8")).hexdigest()[:16]


def slug_from_url(url: str) -> str:
    """El último trozo de la ruta, para fuentes sin id propio: /catalogue/a-light-in-the-attic_1000/index.html → a-light-in-the-attic_1000."""
    parts = [part for part in re.split(r"[/?#]", url.split("://", 1)[-1])[1:] if part and part not in ("index.html", "index.htm")]
    return parts[-1] if parts else ""
