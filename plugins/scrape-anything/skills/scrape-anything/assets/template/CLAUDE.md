@AGENTS.md

## Claude Code en este repo

- La documentación vive en `AGENTS.md` (importado arriba), para que sirva a cualquier agente. Aquí solo va lo específico de Claude Code.
- Proyecto creado con el plugin **Scrape Anything**. Para añadir una fuente de principio a fin: `/scrape-anything:agregar-fuente <url>`.
- Para lanzar la app o comprobar un cambio en el navegador: `make run` (puerto 8000; `PORT=9000 make run` si está ocupado) y
  `make demo` o `make scrape S=<fuente>` para tener datos.
- Para parar procesos, usa el identificador de la tarea o el puerto, nunca un patrón como `celery -A config` (puede coincidir con
  el worker de otro proyecto).
