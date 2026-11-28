# AGENTS.md · __SA_PROJECT_NAME__

__SA_DESCRIPTION__. Agregador hecho con la plantilla de **Scrape Anything** (patrón de Rentadar y JobRadar): muchas fuentes, un
solo catálogo sin duplicados. Este fichero es para cualquier agente que trabaje en el repo.

## Stack y comandos

Django 5.2 · Celery + Redis (opcional en local) · SQLite en local, Postgres en producción · requests + BeautifulSoup · Playwright
solo para fuentes que pintan con JavaScript.

```bash
make setup                     # venv, dependencias, .env y migraciones
make test                      # tests sin red (tienen que pasar siempre)
make run                       # web en http://localhost:8000 · /panel/ (personal) · /admin/ · /api/items
make dry S=<fuente>            # lo que daría una fuente contra la web real, sin guardar nada
make scrape S=<fuente>         # rastrearla ahora (respeta su intervalo; --force a mano para saltárselo)
make worker                    # Celery worker + programador (con Redis y CELERY_EAGER=false)
make superuser                 # para entrar en /admin y /panel (interactivo; un agente: ver abajo)
make recon URLS="https://..."  # analizar URLs nuevas: qué se puede rastrear y cómo
make capture S=<fuente> URL="https://..." NAME=<fichero>   # guardar una respuesta real para los tests
```

Los comandos de Django van con el Python del entorno: `.venv/bin/python manage.py <comando>` (o activa antes `.venv`; en macOS no
hay `python` a secas). Superusuario sin preguntas, para un agente:
`DJANGO_SUPERUSER_PASSWORD=<clave> .venv/bin/python manage.py createsuperuser --noinput --username admin --email admin@example.com`.

## El patrón: una fuente = una estrategia

```
            Programador (Celery beat, cada 15 min)  ·  Panel /panel/  ·  manage.py scrape
                                      │  request_run → dispatch → execute_run      (scraper/crawl.py)
                                      ▼
        SOURCES (scraper/sources/__init__.py)  ──►  SourceAdapter de cada fuente      (scraper/sources/<slug>.py)
                fetch()/search_page() trae · fetch_details() completa · parse() → RawItem (sin red)
                                      │
                                      ▼
        catalog/ingest.py: normalizar con catalog/schema.py → ¿en ámbito? → huella (dedup_key) → mezclar lo mejor
                                      │
                                      ▼
                   Item (único) ──< Appearance (una por fuente, con su `raw`) >── Source ──< ScrapeRun
                                      │
                                      ▼
                    catalog/selectors.py ──► web (/, /i/<id>/) y API (/api/items) con los mismos filtros
```

| Rol | Dónde | Qué hace |
|---|---|---|
| Strategy | `scraper/sources/base.py` → `SourceAdapter` | Interfaz común y reglas de todas las fuentes (`SourceHttp`) |
| Estrategias concretas | `scraper/sources/<slug>.py` | Saber leer *esa* fuente; nada más |
| Registro | `scraper/sources/__init__.py` → `SOURCES` | Qué fuentes hay |
| Contexto | `scraper/crawl.py` | Cuándo y cómo se rastrea, sin saber de qué fuente es |
| Dominio | `catalog/schema.py` | Campos propios, cuándo dos apariciones son lo mismo (`dedup_key`) y qué entra (`in_scope`) |
| Ingesta | `catalog/ingest.py` | Limpiar, deduplicar y mezclar lo mejor de cada fuente |

Decisiones que no se cambian sin hablarlo:

1. **Todo en la base de datos.** La fila de `ScrapeRun` existe desde que se pide: es la cola y el historial. Un worker que muere
   deja la fila «en curso» y `recover_stale` la cierra.
2. **Un «no» es un no.** 401/403/407/429/451, una página de comprobación antibots o un muro de login paran el rastreo y pausan la
   fuente `SCRAPER_BLOCK_PAUSE_HOURS`. No se reintenta, no se cambia de User-Agent, no se rotan IPs, no se resuelven captchas.
   El User-Agent dice quién somos (`SCRAPER_USER_AGENT`).
3. **El intervalo mínimo de cada fuente se respeta siempre** (`min_interval_hours`), venga del panel, del programador o de la
   línea de comandos. Solo `--force`, a mano.
4. **Lo de cada fuente se guarda tal cual** (`Appearance.raw`): `manage.py reparse` vuelve a leerlo sin pedir nada.
5. **Mejor un duplicado que dos cosas mezcladas**: `dedup_key` solo junta con un criterio fiable.
6. **Datos reales primero**: no se escriben selectores ni rutas de JSON sin una respuesta real guardada en
   `scraper/tests/fixtures/<slug>/`.

## Añadir una fuente

Con Claude Code y el plugin Scrape Anything: `/scrape-anything:agregar-fuente <url>`. A mano:

1. **¿Se puede?** `python3 tools/recon.py --out recon <url>`: robots.txt, protección, si hay API, feed, JSON incrustado o HTML.
   Si es «⛔ Protegida» o pide login, no se rastrea: busca una API oficial, un feed, un acuerdo o la carga manual. Apunta lo que
   dicen su robots.txt y sus condiciones (con fecha) en `access_note`.
2. **Respuestas reales**: `.venv/bin/python manage.py capture_page <slug> <url> <nombre>` (una por página: listado, siguiente
   página, ficha). Anonimiza emails y teléfonos; de las claves que avisa, vacía con `--redact clave` las que lleven datos de
   particulares (el nombre de una empresa o de un personaje público puede quedarse).
3. **La estrategia**: `scraper/sources/<slug>.py`, subclase de `SourceAdapter` (copia la receta más parecida del plugin, en
   `references/recetas.md`, o una fuente del proyecto). Parseo en funciones puras a nivel de módulo. `slug`, `name`, `homepage`, `kind`, `access_note`,
   `min_interval_hours`, `request_delay`, y `fetch()` o `search_page()`, `parse()` y, si hace falta, `details` + `fetch_details()`
   + `signature()`. Los campos propios van en `attributes` con las claves de `catalog/schema.py`.
4. **Registro**: añádela a `SOURCES`.
5. **Tests**: `scraper/tests/test_sources_<slug>.py` con `class <Slug>Contract(SourceContract, TestCase)` y sus `pages`, `expected`
   y `min_items`. La primera vez crea `<expected>.expected.json`: **revísalo campo a campo** contra la página. Añade tests propios
   de lo particular (la última página, un elemento sin precio...).
6. **Prueba real**: `make dry S=<slug>` y luego `make scrape S=<slug>`.
7. **Documenta**: fila nueva en la tabla «Fuentes» de abajo.

## Fuentes

| Fuente | `slug` | Cómo | Acceso y condiciones | Estado |
|---|---|---|---|---|
| Books to Scrape (demo) | `demo` | HTML: listado + ficha | Web de prueba de toscrape.com, hecha para practicar scraping | Ejemplo: bórrala cuando haya fuentes reales |

Fuera, y por qué (para no repetir la investigación):

| Web | Motivo |
|---|---|
| — | — |

## El dominio (catalog/schema.py)

- `FIELDS`: los campos propios (`key`, `label`, `kind`, `filter`, `merge`, `unit`, `in_card`). Cambiarlos no necesita migración;
  después, `.venv/bin/python manage.py reparse` vuelve a leer lo guardado. Los tests del motor y del catálogo usan su propio
  esquema (`catalog/tests/schema_for_tests.py`), así que no dependen de este; la batería de cada fuente sí lo comprueba.
- `CORE_FIELDS`: qué columnas comunes se enseñan (precio, imagen, ubicación, categoría, descripción, etiquetas).
- `dedup_key(item)`: la clave que junta apariciones de fuentes distintas (o None). Si cambia: `.venv/bin/python manage.py reparse --rebuild --yes`.
- Límites al guardar: título 300 caracteres, campos propios de texto 500. Si el dato principal es un texto largo (una cita, una
  reseña), va entero en la descripción y el título es su principio.
- `in_scope(item)`: qué entra en el catálogo (lo demás se cuenta como «fuera de ámbito» en cada rastreo, con ejemplos).

## Operación

- **Interruptores**: `CRAWL_ENABLED` (el programador solo lanza con esto), pausa general en `/panel/`, cada fuente se activa o se
  apaga en el panel o en el admin. `SCRAPER_EXCLUDED_SOURCES` deja fuentes del código fuera de un despliegue.
- **Tareas** (`scraper/schedule.py`): `crawl_all` cada 15 min (lanza lo que toca, reenvía lo encolado que se perdió, cierra lo
  colgado) y `expire_stale` diaria (retira lo que nadie enseña desde `ITEMS_STALE_AFTER_DAYS`).
- **Carga completa** (`make backfill S=<slug>`): cada búsqueda hasta el final. Si la fuente es `is_exhaustive` y llega entera,
  retira lo suyo que ya no publica (nunca más del 30 % de golpe: eso es un recorrido cortado, no el mercado).
- **Salud**: el panel avisa de fuentes que fallan seguido, de las que responden pero ya no dan nada (página cambiada) y de las que
  dan campos que el esquema no conoce. `/healthz` para monitores.
- **Ganchos del dominio**: `catalog.signals.items_ingested` al acabar cada rastreo con cambios (avisos, recalcular algo).

## Convenciones

- Comentarios, docstrings y mensajes en español; identificadores en inglés.
- `logging`, nada de `print` (salvo en comandos).
- Funciones puras para parsear (página → datos), testeables sin red. `make test` no puede necesitar red ni claves.
- Ramas para cada cambio (`feat/source-<slug>`); no hacer commit en `main` ni push sin que lo pidan.

## Antes de terminar un cambio

`make test` en verde y `make check` (migraciones al día). Si tocaste una fuente: `make dry S=<slug>` contra la web real.
