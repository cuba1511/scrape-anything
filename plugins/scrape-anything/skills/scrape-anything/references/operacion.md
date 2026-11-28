# Operación y producción

## Índice

1. [Local](#1-local)
2. [Producción](#2-producción)
3. [Variables de entorno](#3-variables-de-entorno)
4. [El programador y las cargas completas](#4-el-programador-y-las-cargas-completas)
5. [Salud y qué mirar](#5-salud-y-qué-mirar)
6. [Rendimiento](#6-rendimiento)
7. [Lo que se dejó fuera a propósito](#7-lo-que-se-dejó-fuera-a-propósito)

## 1. Local

- `make setup && make test && make run`. SQLite, sin Redis: con `CELERY_EAGER=true` (viene así en `.env`) el botón «Rastrear» del
  panel hace el rastreo en el acto, en la misma petición.
- Para probar como en producción: `make db-up` (Postgres en 5433 y Redis en 6380, en Docker), `DATABASE_URL` y `REDIS_URL` en
  `.env`, `CELERY_EAGER=false`, `CRAWL_ENABLED=true` y `make worker` (worker + programador).
- Si en la misma máquina hay workers de otros proyectos, páralos por su identificador o su puerto, nunca con un patrón como
  `pkill -f "celery -A config"`.

## 2. Producción

Tres procesos con la misma imagen (`Dockerfile`) y el mismo entorno (dentro de la imagen hay `python`; en local, `.venv/bin/python`):

| Proceso | Comando |
|---|---|
| Web | `gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3` (el CMD de la imagen) |
| Worker + programador | `celery -A config worker -B -l info` (uno solo con `-B`: dos programadores lanzarían todo dos veces) |
| Migraciones (al desplegar) | `python manage.py migrate --noinput` |

Necesita Postgres (`DATABASE_URL`) y Redis (`REDIS_URL`). Delante, un proxy con HTTPS (Caddy o Nginx) y `BEHIND_TLS_PROXY=true`.
`DEBUG=false` exige `SECRET_KEY` y `ALLOWED_HOSTS` (y `CSRF_TRUSTED_ORIGINS` con el dominio en https). Los estáticos los sirve
WhiteNoise (la imagen ya hace `collectstatic`). Comprueba con `python manage.py check --deploy`.

Sin Celery (un servidor pequeño): `CELERY_EAGER=true` y un cron cada 15 minutos con `python manage.py crawl_all` y otro diario con
`python manage.py expire_stale`. Cada rastreo se hace dentro de ese proceso.

## 3. Variables de entorno

| Variable | Por defecto | Para qué |
|---|---|---|
| `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | — | Django |
| `SITE_NAME`, `SITE_URL` | nombre del proyecto, localhost | Títulos y contacto del robot |
| `DATABASE_URL` | SQLite | `postgres://usuario:clave@host:5432/nombre` |
| `REDIS_URL` | — | Cola de Celery y caché |
| `CELERY_EAGER` | false (true en el `.env` local) | Tareas en el acto, sin worker |
| `CRAWL_ENABLED` | false | El programador solo lanza rastreos con esto |
| `SCRAPER_BOT_NAME`, `SCRAPER_CONTACT` | `<Nombre>Bot`, `SITE_URL` | User-Agent: `<bot>/1.0 (+<contacto>)` |
| `SCRAPER_BLOCK_PAUSE_HOURS` | 24 | Pausa de una fuente que dice que no |
| `SCRAPER_RUN_STALE_HOURS` | 2 | Un rastreo sin avanzar en este tiempo murió con su worker |
| `SCRAPER_EXCLUDED_SOURCES` | — | Fuentes del código que no se usan en este despliegue |
| `ITEMS_STALE_AFTER_DAYS` | 14 | Lo que nadie enseña desde hace tanto se retira |
| `BROWSER_CDP_URL`, `BROWSER_HEADLESS` | Chromium local | Fuentes con `kind = "browser"` |
| Claves de fuentes | — | Las que pidan sus `required_settings` |

## 4. El programador y las cargas completas

- `crawl_all` cada 15 minutos: recoge lo colgado (`recover_stale`), reenvía lo que lleva más de 5 minutos en cola (Redis caído,
  worker reiniciado; reenviar es inocuo) y pide un rastreo a cada fuente activa a la que le toque por su `min_interval_hours`.
- Rastreo periódico: hasta `max_pages` por búsqueda, parando cuando la mitad de una página ya estaba guardada. Así se puede
  rastrear a menudo sin pedir lo que ya se tiene.
- Carga completa (`manage.py backfill <slug>`, botón «Carga completa» del panel o sola cada `backfill_every_days`): cada búsqueda
  hasta el final o hasta `backfill_max_pages`, con el mismo ritmo y las mismas paradas. Se puede repetir: solo actualiza. Si la
  fuente es `is_exhaustive` y la carga llega entera, retira lo suyo que ya no sale, salvo que fuera más del 30 % de lo activo
  (entonces queda «Incompleta» y no retira nada: casi siempre es un recorrido cortado).
- `expire_stale` diaria: retira lo que ninguna fuente enseña desde `ITEMS_STALE_AFTER_DAYS` o ya ha caducado (`expires_at`). Si
  vuelve a salir, se reactiva solo.

## 5. Salud y qué mirar

El panel (`/panel/`) enseña por fuente: estado, último rastreo con sus números, cuándo puede volver y avisos:
- **En pausa**: la fuente dijo que no (403, 429, antibots). Mira el motivo; si es un límite de uso, sube `min_interval_hours` o
  `request_delay`; si es un antibots nuevo, vuelve al reconocimiento: puede que haya que dejarla.
- **Los últimos 3 rastreos han fallado**: red, DNS o la fuente caída.
- **Responde pero no da nada (antes sí)**: casi siempre la página ha cambiado. Guarda una página nueva con `capture_page`, mira qué
  cambió y ajusta la fuente (con su test).
- **Incompleto**: más de la mitad no se entiende (formato cambiado) o falló a mitad.
- **Campos que no están en el esquema**: la fuente da atributos que `catalog/schema.py` no declara (no se guardan).

`/healthz` devuelve 200 si la base de datos responde (para el balanceador o un monitor externo).

## 6. Rendimiento

- La búsqueda de texto es `search_text LIKE %palabra%` sobre texto normalizado. Con decenas de miles de elementos en Postgres,
  añade un índice de trigramas en una migración:
  ```python
  from django.contrib.postgres.indexes import GinIndex, OpClass
  from django.contrib.postgres.operations import TrigramExtension
  # operations = [TrigramExtension(), migrations.AddIndex("item", GinIndex(OpClass("search_text", name="gin_trgm_ops"), name="item_search_trgm"))]
  ```
  (y `"django.contrib.postgres"` en `INSTALLED_APPS`).
- Un campo propio muy filtrado sobre muchos datos: índice de expresión sobre `attributes -> 'campo'` o pásalo a columna.
- Las opciones de los filtros se cachean 10 minutos (`catalog:filter-options`).

## 7. Lo que se dejó fuera a propósito

Para que la base sea simple y fácil de entender; añádelo cuando una fuente lo necesite de verdad:
- **Reanudar cargas completas que se cortan** (JobRadar: `resumable_backfill`, `details.position`, `RESUME_OVERLAP_PAGES`).
- **Cortacircuitos por fuente** que aparta una fuente que falla en bucle sin bloquear (Rentadar: `circuit.py`). Aquí, un bloqueo ya
  pausa la fuente y los fallos de red solo cuestan un rastreo cada `min_interval_hours`.
- **Revisita de fichas** para saber si siguen publicadas en fuentes no exhaustivas (Rentadar: `revisit.py`). Aquí se retiran por
  antigüedad (`expire_stale`).
- **Búsquedas configurables en marcha** (JobRadar: `SearchQuery`, palabras clave desde el panel). Aquí las búsquedas están en el
  código (`searches()`); para hacerlas configurables, un modelo y leerlo en `searches()`.
- **Capa de agentes** (JobRadar: `agentkit`, MCP y REST con permisos y auditoría).
- **Saltarse protecciones antibots**: no se añade (ver `reconocimiento.md`, apartado 3).
