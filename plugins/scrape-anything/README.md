# Scrape Anything (plugin de Claude Code)

Crea agregadores de datos de muchas fuentes a partir de unas URLs, con el patrón de Rentadar y JobRadar: una clase por fuente
(patrón Strategy) y todo lo demás común.

## Skills

- **`/scrape-anything:scrape-anything <URLs>`**: de principio a fin. Analiza cada URL (robots.txt, antibots, login, API, feed,
  JSON incrustado, HTML) y dice cuáles se pueden rastrear y cuáles están protegidas; deja elegir qué datos sacar de cada página o en
  general; genera una app Django con deduplicación entre fuentes, programador (Celery), panel del motor, web y API; escribe una
  estrategia por fuente con tests sobre respuestas reales y la prueba contra la web real. También sirve solo para el análisis.
- **`/scrape-anything:agregar-fuente <URL>`**: añade una fuente a un agregador ya creado con este plugin.

Los dos se activan solos cuando pides algo parecido («quiero juntar las ofertas de estas webs», «¿se puede scrapear esto?»).

## Qué hay dentro

```
skills/scrape-anything/
  SKILL.md                  el flujo: encargo → reconocimiento → qué datos → construcción → prueba real → entrega
  scripts/recon.py          reconocimiento de URLs (solo biblioteca estándar; --render con Playwright)
  scripts/scaffold.py       crea el proyecto desde la plantilla
  scripts/quitar_demo.py    quita la fuente de ejemplo cuando llegan las de verdad
  assets/template/          la app Django (más de cien tests): motor, catálogo, panel, web, API, fuente de ejemplo
  references/               reconocimiento, esquema, recetas de fuentes, arquitectura y operación
skills/agregar-fuente/SKILL.md
```

## Requisitos

Python 3 para el reconocimiento; Python 3.12 para la app generada (`make setup`). Docker solo si quieres Postgres y Redis en
local. Playwright solo para fuentes que pintan sus datos con JavaScript.

## Reglas

Las del motor de JobRadar: User-Agent propio (sin hacerse pasar por un navegador), pausa entre peticiones, intervalo mínimo por
fuente y, si una web dice que no (403, 429, página antibots, login), la fuente se pausa: ni reintentos ni rodeos. robots.txt y
las condiciones de cada fuente se leen y se apuntan.
