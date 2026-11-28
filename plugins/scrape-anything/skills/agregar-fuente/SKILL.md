---
name: agregar-fuente
description: Añade una fuente nueva (una web, una API, un feed) a un agregador creado con Scrape Anything, de principio a fin y con el patrón Strategy: reconocimiento de la URL, respuestas reales guardadas, la clase de la fuente, su registro, su batería de contrato, prueba contra la web real y documentación. Úsalo cuando se pida integrar, añadir, conectar o soportar otra fuente, portal o web en un proyecto que tenga `.scrape-anything.json` o `scraper/sources/base.py` con `SourceAdapter`, o adaptar una fuente que ha dejado de funcionar porque la web cambió.
argument-hint: <URL de la fuente nueva>
---

# Añadir una fuente a un agregador de Scrape Anything

Objetivo: que `$ARGUMENTS` entre por el mismo motor que las demás tocando **solo** `scraper/sources/<slug>.py`, el registro
(`scraper/sources/__init__.py`), sus tests y fixtures, `AGENTS.md` y, si da campos nuevos, `catalog/schema.py`. Si te ves cambiando
`scraper/crawl.py`, `catalog/ingest.py` o las vistas, para: o falta algo en la interfaz (propónlo antes) o no es una fuente que encaje.

Las rutas `../scrape-anything/...` son relativas a la carpeta de este skill (la que aparece como «Base directory» al cargarlo): ahí
están los scripts y las referencias del skill principal. En el proyecto, los comandos de Django van con su Python:
`.venv/bin/python manage.py ...` (en macOS no hay `python` a secas) o los atajos de `make`.

## 0. ¿Es un proyecto de Scrape Anything?

Tiene que haber `.scrape-anything.json` o `scraper/sources/base.py` con `class SourceAdapter`. Lee `AGENTS.md` (sobre todo «Añadir
una fuente» y la tabla «Fuentes»), `catalog/schema.py` y la fuente que más se parezca. Si no hay `.venv`, `make setup`. Comprueba
que `make test` sale en verde antes de tocar nada. Si no es un proyecto de la plantilla, dilo y propón el skill `scrape-anything`
para crear uno.

## 1. ¿Se puede?

```bash
make recon URLS="<url>"       # con el robot del proyecto (su robots.txt puede tener reglas para él)
                              # sin make: python3 tools/recon.py --out recon --bot-name <SCRAPER_BOT_NAME> <url>
```

Lee `recon/report.md` y decide con `../scrape-anything/references/reconocimiento.md`:
- ⛔ protegida (antibots, captcha) o pide login → no se construye. Explica por qué y ofrece alternativas (API oficial, feed, acuerdo,
  carga manual) y apúntala en «Fuera, y por qué» de `AGENTS.md` si la persona la descarta.
- ⛔ robots.txt no lo permite → solo si la persona lo decide sabiendo lo que implica (uso, ritmo mínimo), con
  `recon.py --check-disallowed` y la decisión escrita en `access_note`.
- ⚠️ se pinta en el navegador → repite con `--render` y usa la API que llama la página si la hay.
- Busca también condiciones de uso y datos personales (apartado 5 de esa referencia). Con una API o un feed, el informe enseña los
  enlaces de la portada. Si la página de condiciones responde 403 o no se puede leer, no insistas: busca un extracto con el buscador
  o pídesela a la persona, y apunta en `access_note` de dónde sale lo que dices.

Si hay que decidir algo (entra o no, qué hacer con una protegida), pregunta antes de seguir.

## 2. Qué datos da y cómo encajan

Con las respuestas del reconocimiento, haz la correspondencia entre lo que trae la fuente y el esquema actual: columnas comunes
(título, enlace, precio, imagen, ubicación, categoría, descripción, fechas) y cada campo de `catalog/schema.py`. Si la fuente trae
algo útil que el esquema no tiene, o le falta algo importante, díselo a la persona y que decida (añadir el campo es tocar `FIELDS`
y `.venv/bin/python manage.py reparse`). Comprueba que `dedup_key` funciona con lo que da esta fuente: si las demás juntan por un
identificador que esta no tiene, sus elementos no se juntarán con los de las otras (dilo).

## 3. Respuestas reales

**Sin respuestas reales no se escriben selectores ni rutas de JSON.**

```bash
make capture S=<slug> URL="<url del listado>" NAME=<nombre>.html      # una por página (.json si es una API, .xml si es un feed)
make capture S=<slug> URL="<url de una ficha>" NAME=detail-<id>.html  # si tiene `details`, una o dos fichas
# lo que ya bajó el reconocimiento, sin volver a pedirlo:
.venv/bin/python manage.py capture_page <slug> "<url>" <nombre> --from-file recon/<carpeta>/response.<ext>
```

Si pasa de 200 KB se guarda comprimido (`<nombre>.gz`): ese es el nombre que va en `pages` del test.

Guarda la primera página, la segunda (o la última, si se llega con una petición) y las fichas que vayas a usar. De las claves que
avisa, vacía solo las que lleven datos de particulares (`.venv/bin/python manage.py capture_page ... --redact clave`); el nombre de
una empresa o de un personaje público es un dato y se queda. Si `capture_page` falla con «La fuente ha respondido HTTP 403», es un
«no»: vuelve al paso 1.

## 4. La fuente

Crea `scraper/sources/<slug>.py` desde la receta más parecida de `../scrape-anything/references/recetas.md` (API paginada, cursor,
feed, HTML, listado + ficha, JSON incrustado, JSON-LD, navegador, Shopify, WordPress, ATS) o de una fuente del proyecto:

- `slug` (minúsculas, números, `-`, `_`), `name`, `homepage`, `kind`, `access_note` (cómo se accede y qué dicen su robots.txt y sus
  condiciones, con fecha), `min_interval_hours` (≥ 1, lo que pida la fuente) y `request_delay` (≥ 0,5; el Crawl-delay si lo hay).
- `fetch()` o `searches()` + `search_page()`; `details` + `fetch_details()` + `signature()` si el listado no trae todo;
  `parse()` sin red, con los campos propios en `attributes` y solo con claves del esquema.
- Parseo en funciones puras a nivel de módulo (página → datos). Si falta lo que se busca, `ensure_not_blocked(html, ...)`.
- Paginación: el final lo dice la fuente (total de páginas, siguiente, cursor), no el tamaño de la página.
- `is_exhaustive = True` solo si una carga completa ve todo lo que publica (permite retirar lo que desaparece).
- De particulares no se guardan nombre, teléfono ni correo.

## 5. Registro

Añade la clase a la tupla de `SOURCES` en `scraper/sources/__init__.py`. Si necesita clave: `required_settings`, la variable en
`config/settings.py` y en `.env.example` (vacía), y `setup_hint`.

## 6. Tests (sin red)

`scraper/tests/test_sources_<slug>.py`:

```python
class <Slug>Contract(SourceContract, TestCase):
    adapter_class = <Slug>Source
    pages = {"<url exacta, con parámetros>": "<fichero guardado>", ...}
    expected = "<nombre sin .expected.json>"
    min_items = <los que trae la página>
    # limit = 2   # con details: una ficha guardada por cada uno
```

más tests propios de lo particular (última página, elemento sin precio, moneda, lo que no es un elemento, ids repetidos). La
primera pasada crea `fixtures/<slug>/<expected>.expected.json`: **revísalo campo a campo contra la página guardada**; es lo que
afirmas que da la fuente. Si la página trae muchos elementos (un feed de 100), pon `limit = 10` en la batería: lo esperado queda
revisable y lo raro va a tests propios.
Si cambias la fuente a propósito: `UPDATE_EXPECTED=1 .venv/bin/python manage.py test scraper.tests.test_sources_<slug>` y revisa el
diff. Si se solapa con otra fuente, un test con las respuestas de las dos que compruebe que lo mismo sale una vez (recetas,
apartado 15). `make test` entero en verde.

## 7. Prueba real

```bash
make dry S=<slug>          # lo que da la web real ahora, sin guardar: tiene que coincidir con los tests
make scrape S=<slug>       # rastreo de verdad (respeta el intervalo)
```

Mira los números (leídos, nuevos, actualizados y cuántos se han juntado con lo de otra fuente, no válidos con ejemplos, campos que
el esquema no conoce).

## 8. Documentación y cierre

- Fila nueva en la tabla «Fuentes» de `AGENTS.md`: fuente, slug, cómo se lee, acceso y condiciones (con fecha), estado
  (qué se verificó contra la web real).
- Si es un repo git, rama `feat/source-<slug>`; no hagas commit en `main` ni push sin que te lo pidan.
- Resume: qué se verificó contra páginas reales y qué no, qué campos da, cómo se junta con las demás y qué tests hay.
