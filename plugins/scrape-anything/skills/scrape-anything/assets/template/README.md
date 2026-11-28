# __SA_PROJECT_NAME__

__SA_DESCRIPTION__.

Lo que publican varias fuentes sale una sola vez, con el enlace a cada una. Hecho con la plantilla de Scrape Anything: una clase
por fuente (patrón Strategy) y todo lo demás común.

## Arrancar

Necesitas Python 3.12 (Docker solo si quieres Postgres y Redis en local).

```bash
make setup      # venv, dependencias, .env y migraciones
make test       # tests, sin red
make demo       # rellena con la fuente de ejemplo (bórrala cuando haya fuentes reales)
make run        # http://localhost:8000
```

- Web: http://localhost:8000/ · API: http://localhost:8000/api/items (los mismos filtros que la web)
- Panel del motor (personal; `make superuser`): http://localhost:8000/panel/

## Rastrear

```bash
make dry S=<fuente>        # lo que daría, sin guardar nada
make scrape S=<fuente>     # ahora, respetando su intervalo mínimo
make worker                # programador: cada fuente a su ritmo (CRAWL_ENABLED=true, Redis y CELERY_EAGER=false)
```

Reglas de todas las fuentes: un User-Agent propio que dice quién somos, una pausa entre peticiones, un intervalo mínimo entre
rastreos y, si una fuente dice que no (403, 429, página antibots, login), se para y queda en pausa: ni reintentos ni rodeos.

## Más

- [`AGENTS.md`](AGENTS.md): arquitectura, cómo añadir una fuente, tabla de fuentes y decisiones.
- `make help`: todos los comandos.
