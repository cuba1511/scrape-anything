# Arquitectura del agregador

El patrón que comparten Rentadar (inmobiliario) y JobRadar (empleo), destilado en una plantilla genérica.

## Índice

1. [La idea](#1-la-idea)
2. [Mapa del proyecto generado](#2-mapa-del-proyecto-generado)
3. [Un rastreo, paso a paso](#3-un-rastreo-paso-a-paso)
4. [De dónde sale cada pieza](#4-de-dónde-sale-cada-pieza)
5. [Decisiones](#5-decisiones)
6. [Cómo se amplía](#6-cómo-se-amplía)

## 1. La idea

Patrón Strategy: cada fuente es una estrategia intercambiable que solo sabe leer *esa* web. El resto del motor no sabe de qué
fuente viene nada: habla con la interfaz `SourceAdapter`.

| Rol del patrón | Dónde | Responsabilidad |
|---|---|---|
| Strategy | `scraper/sources/base.py` → `SourceAdapter` | Interfaz común + reglas de todas (`SourceHttp`: User-Agent, pausa, «un no es un no») |
| Estrategias concretas | `scraper/sources/<slug>.py` | `fetch`/`search_page` (traer), `fetch_details` (completar), `parse` (leer, sin red) |
| Registro | `scraper/sources/__init__.py` → `SOURCES` | Qué fuentes existen |
| Contexto | `scraper/crawl.py` | Cuándo y cómo se rastrea: cola, intervalos, pausas, paginación, fichas |
| Dominio | `catalog/schema.py` | Campos propios, `dedup_key`, `in_scope` |
| Ingesta | `catalog/ingest.py` | Normalizar, deduplicar y mezclar lo mejor de cada fuente |
| Lectura | `catalog/selectors.py` + `filters.py` | Lo mismo para la web y la API |

## 2. Mapa del proyecto generado

```
config/                 settings (todo por entorno), urls, celery (beat desde scraper/schedule.py)
scraper/                el motor
  sources/base.py       SourceAdapter, RawItem, Search, SearchPage, Walk, SourceHttp, SourceError, SourceBlocked
  sources/parsing.py    next_data, script_json, embedded_json, js_literal, json_ld, parse_feed, soup, text_of, parse_money...
  sources/browser.py    BrowserClient (Playwright, opcional) para kind = "browser"
  sources/demo.py       fuente de ejemplo (books.toscrape.com): listado + ficha. Se quita con scripts/quitar_demo.py del plugin
  sources/__init__.py   SOURCES
  models.py             Source (estado en marcha), ScrapeRun (cola + historial), CrawlControl (pausa general)
  crawl.py              request_run, dispatch, execute_run, crawl_all, recover_stale, dry_run, reparse
  tasks.py, schedule.py Celery: crawl_source, crawl_all (cada 15 min), expire_stale (diaria)
  panel.py, views.py    /panel/ (personal) y /healthz
  capture.py            fixtures anonimizados (capture_page)
  management/commands/  scrape (--dry-run, --force, --backfill), backfill, crawl_all, capture_page, reparse, expire_stale
  tests/                contract.py (batería de contrato), fakes.py, fixtures/<slug>/ y fixtures/_blocked/, tests del motor
                        (con su propio esquema: catalog/tests/schema_for_tests.py, para no depender del dominio)
catalog/                el dominio
  models.py             Item (único, huella) ──< Appearance (por fuente, con raw) >── Source
  schema.py             FIELDS, CORE_FIELDS, dedup_key, in_scope
  normalize.py          clean_text, fold, key_text, safe_url, sanitize_html, parse_number, parse_money, to_datetime...
  ingest.py             ingest, merge, touch, expire_stale, close_unlisted
  filters.py, selectors.py, views.py   web (/, /i/<id>/) y API (/api/items, /api/items/<id>, /api/sources)
  signals.py            items_ingested: ganchos del dominio sin tocar el motor
tools/recon.py          el reconocimiento, para fuentes nuevas
AGENTS.md, CLAUDE.md    para agentes: arquitectura, cómo añadir una fuente, tabla de fuentes y decisiones
```

## 3. Un rastreo, paso a paso

```
crawl_all (cada 15 min, con CRAWL_ENABLED)          panel «Rastrear»          manage.py scrape <slug>
        └──────────────────────────┬──────────────────────┴──────────────────────────┘
                                   ▼
request_run: ¿existe y está en el código? ¿activa? ¿configurada? ¿en pausa (general o la fuente)? ¿ya hay uno en marcha?
             ¿respeta min_interval_hours? → fila ScrapeRun «en cola» (o RunNotAllowed con el motivo)
                                   ▼
dispatch → Celery (o en el acto con CELERY_EAGER / el comando)
                                   ▼
execute_run: lo reclama una sola vez (UPDATE ... WHERE status=queued) → adapter = SOURCES[slug]() → Walk
   para cada payload de adapter.fetch()          (las páginas paran en max_pages o cuando la mitad de una ya estaba guardada)
     · repetido en este rastreo → se salta
     · con details: ya guardado con la misma signature → touch (visto, sin pedir nada)
                    nuevo o cambiado → fetch_details (hasta details_per_run; el resto, al siguiente)
     · parse → ingest: normalizar → in_scope → huella (dedup_key) → misma aparición o mismo elemento → merge → Appearance
   SourceBlocked → BLOCKED y la fuente en pausa · SourceError → PARTIAL (si ya guardó algo) o FAILED
   > 50 % no válidos → PARTIAL («¿ha cambiado el formato?»)
   carga completa entera de una fuente exhaustiva → close_unlisted (nunca más del 30 %)
   → contadores en la fila, last_success_at, señal items_ingested
```

## 4. De dónde sale cada pieza

| Pieza | Origen | Qué se tomó |
|---|---|---|
| `SourceAdapter` con `fetch`/`parse` separados, `Walk`, `SEEN_RATIO` | JobRadar `scraper/sources/base.py` | Traer y leer separados; paginar hasta lo ya visto |
| `SourceHttp` (User-Agent propio, un «no» pausa, reintento solo 5xx) | JobRadar | Las reglas comunes en un solo sitio |
| `ScrapeRun` como cola e historial, `request_run`/`execute_run`/`crawl_all`/`recover_stale` | JobRadar `scraper/crawl.py` | Todo en la BD; reclamar una vez; recuperar lo colgado |
| Carga completa, `is_exhaustive`, `close_unlisted` con tope del 30 % | JobRadar | Retirar por ausencia solo si se vio todo |
| `Item` + `Appearance` con `raw`, huella, mezcla «lo mejor de cada fuente» | JobRadar `Job`/`JobPosting`, `jobs/ingest.py` | Deduplicar entre fuentes; reclasificar sin pedir |
| Listado + ficha, `signature` (precio) para no volver a pedir lo que no cambia | Rentadar (`discover` → `scrape_details`, «mismo precio → solo last_seen») | Ahorrar peticiones en portales grandes |
| JSON incrustado antes que selectores (`embedded_json`, `script_json`, `js_literal`) | Rentadar `fetchers.py` | Más estable que el CSS |
| Fixtures reales anonimizados (`capture_page`) y batería de contrato | Rentadar `capture.py`, `tests/contract.py` | Sin páginas reales no hay fuente; toda fuente cumple lo mismo |
| Panel del motor, salud, «responde pero sin datos» | Los dos | Ver lo que falla sin error |
| Skill para añadir una fuente | Rentadar `nueva-fuente` | Un procedimiento repetible |

Lo que **no** se tomó, a propósito: el navegador remoto de pago y Patchright de Rentadar (para saltar DataDome/Cloudflare), el
`FallbackFetcher` que pasa al navegador cuando el HTTP es bloqueado y la importación de Apify. En esta plantilla un bloqueo es un
«no» (regla de JobRadar).

## 5. Decisiones

1. **Todo en la base de datos.** Nada importante vive solo en la memoria de un proceso ni en Redis: la pausa general es una fila
   (`CrawlControl`), la cola son filas (`ScrapeRun`).
2. **La fuente no sabe guardar ni el motor sabe leer.** Una fuente nueva no toca `crawl.py`, `ingest.py` ni las vistas. Si te ves
   cambiándolos para una fuente, falta algo en la interfaz: proponlo antes.
3. **Funciones puras para leer.** `parse_list(html)`, `parse_detail(html)`, `parse(payload)`: testeables sin red ni BD.
4. **Respetar a la fuente está en el código, no en la buena voluntad.** Intervalo mínimo en `request_run`, pausa en `SourceHttp`,
   pausa automática al bloquear. Solo `--force`, a mano, se salta el intervalo.
5. **Lo que se ve y lo que da la API no divergen**: las dos llaman a `selectors.search_items(ItemFilters)` (hay un test que lo
   comprueba).

## 6. Cómo se amplía

- **Una fuente**: skill `agregar-fuente` (o `AGENTS.md`, «Añadir una fuente»).
- **Un campo**: `catalog/schema.py` + `reparse`.
- **Avisos** (correo, Telegram) cuando entra algo que encaja con una búsqueda guardada: receptor de `catalog.signals.items_ingested`.
- **Agentes** (MCP, herramientas): JobRadar tiene `agentkit`, un registro de herramientas del que salen MCP, REST y el chat, con
  permisos, auditoría y aprobación humana para lo irreversible. Los selectores de `catalog/selectors.py` son el punto de partida
  natural para esas herramientas.
- **Reanudar cargas completas largas** que se cortan (JobRadar: `resumable_backfill`, `details.position`), **cortacircuitos** por
  fuente (Rentadar: `circuit.py`) y **revisita** de fichas para saber si siguen publicadas (Rentadar: `revisit.py`): se dejaron
  fuera para que la base sea simple; añádelos cuando una fuente lo necesite.
