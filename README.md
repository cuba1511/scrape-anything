# Scrape Anything

Marketplace de Claude Code con un plugin, `scrape-anything`, para crear agregadores de datos de muchas fuentes a partir de unas
URLs (el patrón de Rentadar y JobRadar). Detalle del plugin: [`plugins/scrape-anything/README.md`](plugins/scrape-anything/README.md).

## Instalar

```bash
claude plugin marketplace add cuba1511/scrape-anything     # o la carpeta de un clon local, p. ej. ~/Dev/scrape-anything
claude plugin install scrape-anything@scrape-anything
```

El repo es privado: para instalarlo desde GitHub hace falta acceso de lectura y git con credenciales de GitHub.

Luego, en cualquier sesión: `/scrape-anything:scrape-anything https://web1/listado https://web2/api/items ...`, o simplemente
«quiero un agregador de … con estas URLs».

Para probar cambios en el plugin sin reinstalar: `claude --plugin-dir ./plugins/scrape-anything` (esa sesión usa tu copia y no
la instalada). La copia instalada se guarda por versión: para actualizarla, sube `version` en
`plugins/scrape-anything/.claude-plugin/plugin.json`, `claude plugin marketplace update scrape-anything`,
`claude plugin update scrape-anything@scrape-anything` y abre una sesión nueva.

## Desarrollo

```bash
make test        # tests del reconocimiento y del scaffold + la suite completa de la plantilla en un proyecto generado
make validate    # claude plugin validate del plugin y del marketplace
```
