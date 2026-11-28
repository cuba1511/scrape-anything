---
name: scrape-anything
description: Crea de principio a fin un agregador de datos de muchas fuentes (un «radar» como Rentadar o JobRadar) a partir de una lista de URLs, o solo analiza qué se puede rastrear de ellas. Analiza cada web (robots.txt, antibots, login, API, feed, JSON incrustado, HTML), deja elegir qué datos sacar de cada página o en general y genera una app Django completa con el patrón Strategy (una clase por fuente), deduplicación entre fuentes, programador, panel, web y API, con tests sobre respuestas reales. Úsalo siempre que alguien quiera juntar datos de varias webs en un sitio (anuncios, ofertas de empleo, productos y precios, eventos, noticias, coches, subastas...), montar un comparador, un buscador o un monitor sobre varias fuentes, «scrapear estas páginas» de forma continua, o pregunte si una web se puede scrapear, aunque no diga «agregador». No es para sacar una vez una tabla de una sola página.
argument-hint: <URLs de las páginas que quieres agregar>
---

# Scrape Anything: un agregador a partir de unas URLs

Convierte una lista de URLs en una aplicación que las rastrea cada poco, junta lo que dicen en un catálogo sin duplicados y lo
enseña en una web, una API y un panel. Es el patrón de Rentadar y JobRadar empaquetado: **una fuente = una estrategia** (una
clase pequeña que solo sabe leer esa web) y todo lo demás común (pedir con educación, parar ante un «no», deduplicar, programar,
guardar, enseñar). La plantilla ya está escrita y probada (más de cien tests); lo que cambia en cada agregador es el dominio
(`catalog/schema.py`) y las fuentes (`scraper/sources/<slug>.py`).

Las rutas `scripts/...` y `references/...` son relativas a la carpeta de este skill (la que aparece como «Base directory» al
cargarlo). Dentro del proyecto generado, los comandos de Django van con su Python: `.venv/bin/python manage.py ...` (en macOS no
hay `python` a secas), o los atajos de `make` (`make dry S=<fuente>`, `make scrape S=<fuente>`, `make capture ...`).

## El flujo

| Fase | Qué pasa | Quién decide |
|---|---|---|
| 0. Encargo | URLs, de qué va, para quién, dónde se crea | La persona (pregunta solo lo que falte) |
| 1. Reconocimiento | `scripts/recon.py` analiza cada URL: se puede, cómo, o por qué no | **La persona elige qué fuentes entran** |
| 2. Qué datos | Qué trae cada fuente → esquema común, clave de duplicados, qué entra | **La persona elige qué datos sacar** |
| 3. Construcción | Plantilla → esquema → una estrategia por fuente con respuestas reales y su batería de contrato | Tú |
| 4. Prueba real | Rastreo de verdad, duplicados juntados, web y panel | Tú, y enseñas el resultado |
| 5. Entrega | Qué da cada fuente, qué está verificado y qué no, cómo se usa | — |

Si solo quiere saber si unas webs se pueden rastrear, haz las fases 0 y 1 y para ahí con el informe. `recon.py` no necesita
nada instalado (solo Python 3).

## Por qué funciona así (léelo antes de empezar)

- **Datos reales antes que código.** Ningún selector ni ruta de JSON se escribe sin una respuesta real guardada en
  `scraper/tests/fixtures/<slug>/`. Inventarlos produce fuentes que pasan los tests y fallan en producción. Si no se puede bajar
  una página real, no se puede hacer esa fuente: dilo.
- **Un «no» es un no.** Un 401/403/429, una página antibots (Cloudflare, DataDome, Akamai, PerimeterX...), un captcha o un muro
  de login significan que la web no quiere robots ahí. Esta plantilla no los esquiva: sin cambiar el User-Agent por el de un
  navegador, sin rotar IPs, sin navegadores sigilosos, sin resolver captchas, sin servicios que lo hagan por ti. Para esas
  fuentes se buscan caminos legítimos (API oficial, feed, acuerdo, carga manual). Es lo que decidió JobRadar y se explica en
  `references/reconocimiento.md`; si la persona quiere otra cosa, que lo decida sabiendo esto, pero no lo construyas tú.
- **robots.txt y condiciones se leen y se apuntan.** Si prohíben el acceso automatizado, por defecto la fuente queda fuera; la
  persona puede decidir otra cosa para uso personal y a un ritmo mínimo (JobRadar lo hizo con LinkedIn), y la decisión queda
  escrita con fecha en `access_note` y en la tabla de fuentes de `AGENTS.md`.
- **Mejor un duplicado que dos cosas mezcladas.** La clave de deduplicación (`dedup_key`) solo junta con un criterio fiable: un
  identificador común (ISBN, UPC, referencia catastral) o varios campos normalizados. Mezclar dos pisos distintos es peor que
  enseñar uno dos veces.
- **Preguntar lo justo.** Dos decisiones son de la persona y no se toman por ella: qué fuentes entran (fase 1) y qué datos se
  sacan (fase 2). Para lo demás hay valores por defecto razonables: úsalos y dilo.
- **Toda la verificación es tuya.** Los tests tienen que salir en verde, el rastreo real tiene que traer datos y la web tiene
  que enseñarlos. Lo que no hayas podido comprobar se dice como no comprobado, no se da por bueno.

## Fase 0 · Encargo

Saca del mensaje todo lo que puedas y pregunta solo lo que falte, en una sola tanda:

- **URLs** (imprescindible). Mejor una de listado o búsqueda por fuente (de lo más nuevo a lo más viejo, si existe) y, si la
  ficha trae más datos, una ficha. Si solo da nombres de webs, propón tú las URLs de listado y confírmalas en la fase 1.
- **De qué va y cómo se llama un elemento**: «anuncio/anuncios», «oferta/ofertas», «evento/eventos». Si no lo dice, dedúcelo de
  las URLs.
- **Nombre del proyecto** (por defecto, uno corto que encaje: «PisoRadar») y **carpeta** (por defecto la actual si está vacía o
  solo tiene `.git`/`.claude`; si no, `~/Dev/<slug>`).
- **Uso personal o producto público/comercial.** Cambia lo que se puede hacer con cada fuente: muchas APIs y condiciones permiten
  uno y no el otro.
- **Cómo se presenta el robot** (User-Agent): por defecto `<Nombre>Bot/1.0 (+<web o correo de contacto>)`. Es la identidad de su
  app ante las webs: confírmala con la persona antes de pedir nada con ella. Durante el reconocimiento se usa uno genérico.

Comprueba también que hay Python 3.12 (`python3.12 --version`; si no, `PY=python3 make setup` con 3.10–3.13).

## Fase 1 · Reconocimiento

```bash
mkdir -p <carpeta>/recon
python3 scripts/recon.py --out <carpeta>/recon URL1 URL2 ...          # o --file urls.txt
```

Hace una petición por URL (más robots.txt y un sitemap por web), con pausa entre peticiones al mismo host, y no pide lo que
robots.txt prohíbe. Deja `report.md` (léelo entero), `report.json` y una carpeta por URL con la respuesta, el JSON-LD, el estado
incrustado y las listas de elementos que ha encontrado (`items.json`). Si una página sale «⚠️ Se pinta en el navegador»,
repite esa URL con `--render` (necesita Playwright): enseña el texto que aparece con JavaScript y las llamadas JSON que hace la
página, que casi siempre son mejor fuente que el HTML.

Con el informe, decide para cada URL cómo se leería, de lo más estable a lo menos: API pública o feed → JSON incrustado o JSON-LD
→ HTML de servidor → navegador. Mira también las pistas de plataforma (Shopify → `/products.json`; WordPress → `/wp-json/`;
Greenhouse, Lever, Ashby → su API pública) y los enlaces a condiciones o a una API para desarrolladores. El detalle de cada
veredicto, cada antibots y qué hacer con cada caso está en `references/reconocimiento.md`: léelo la primera vez.

Enséñale a la persona una tabla corta, una fila por fuente:

| Fuente | Veredicto | Cómo se leería | Datos que trae | Notas |
|---|---|---|---|---|
| fotocasa.es | ✅ | HTTP · JSON incrustado (`__initial_props__`) | precio, m², habitaciones, coordenadas… | 31 por página |
| idealista.com | ⛔ | — | — | DataDome: página de desafío (403) |

Para cada ⛔ explica por qué en una línea y ofrece las alternativas que haya (API oficial o de partners, feed, acuerdo, carga
manual en el admin). Para cada ⚠️ (robots.txt con Crawl-delay, antibots delante que de momento deja pasar, condiciones que hay que
leer), di qué implica. **Pregunta qué fuentes entran** (AskUserQuestion con selección múltiple si son pocas; si no, que conteste
en texto) y no sigas sin respuesta. Si decide usar una que robots.txt no permite, repite su reconocimiento con
`--check-disallowed` y apunta la decisión; una protegida por antibots no se construye.

## Fase 2 · Qué datos

Para cada fuente que entra, lee lo que trae de verdad: las claves y los ejemplos de `items.json`, los `jsonld.json` y
`embedded-*.json`, los campos del feed o el HTML guardado. Si una ficha trae datos que el listado no tiene (descripción,
características), cuenta con pedir la ficha (`details`). Después propón **un esquema común**:

- **Columnas comunes** que tengan sentido en este dominio: título, enlace, precio y moneda, imagen, ubicación, categoría,
  descripción, etiquetas, fechas.
- **Campos propios** (van a `Item.attributes`): para cada uno, nombre, tipo, si se filtra y cómo, y qué hacer si dos fuentes no
  coinciden.
- **Cuándo dos apariciones son el mismo elemento** (`dedup_key`) y **qué entra** en el catálogo (`in_scope`).

Enséñalo como una matriz campo × fuente, para que se vea qué da cada una:

| Campo | Tipo · filtro | fotocasa | habitaclia | pisos.com |
|---|---|---|---|---|
| precio | columna · rango | `price` | `price.amount` | texto «250.000 €» |
| habitaciones | int · rango | `features.rooms` | `rooms` | — |

y **pregunta**: «¿Qué datos quieres? Puedes decirlo en general o por fuente». Lo que no dé una fuente queda vacío para ella; no
se inventa ni se calcula a ojo. Guía para elegir tipos, filtros, reglas de mezcla y claves de duplicados por dominio:
`references/esquema.md`.

## Fase 3 · Construcción

1. **Plantilla.** `python3 scripts/scaffold.py --dest <carpeta> --name "<Nombre>" --item <singular> --items <plural> --bot-name <Bot>
   --contact <url-o-correo> --description "<una frase>"`. No sobrescribe nada. Después `cd <carpeta> && make setup && make test`:
   la base tiene que salir en verde **antes** de tocar nada (si no, para y arréglalo o dilo). Ese verde prueba la plantilla con su
   fuente de ejemplo (libros de books.toscrape.com).
2. **Fuera la fuente de ejemplo y dentro el esquema.** `python3 scripts/quitar_demo.py <carpeta>` (borra la fuente, su test y sus
   fixtures, la quita del registro, de `make demo` y de los README) y reescribe `catalog/schema.py` con lo acordado: `FIELDS`,
   `CORE_FIELDS`, `dedup_key` e `in_scope`. Las dos cosas a la vez: la batería de la fuente de ejemplo depende de su esquema de
   libros. `make test` tiene que seguir en verde (los tests del motor usan su propio esquema, `catalog/tests/schema_for_tests.py`).
3. **Cada fuente** (en este orden, una a una; el paso a paso y el código de cada tipo de fuente están en `references/recetas.md`):
   1. Respuestas reales: `make capture S=<slug> URL="<url>" NAME=<fichero>` (`.html`, `.json` o `.xml`; listado, la página siguiente y
      una o dos fichas si tiene `details`). Lo que ya bajó el reconocimiento se reutiliza sin pedirlo otra vez:
      `.venv/bin/python manage.py capture_page <slug> "<url>" <fichero> --from-file recon/<carpeta>/response.<ext>`. Si pasa de
      200 KB se guarda como `<fichero>.gz` (ese nombre va en el test). De las claves que avisa, vacía con `--redact clave` solo las
      que lleven datos de particulares; el nombre de una empresa o de un personaje público es un dato y se queda.
   2. `scraper/sources/<slug>.py`: copia la receta más parecida. Parseo en funciones puras; los campos propios en `attributes` con
      las claves del esquema; `access_note` con cómo se accede y qué dicen su robots.txt y sus condiciones, con fecha.
   3. Regístrala en `SOURCES` (`scraper/sources/__init__.py`).
   4. `scraper/tests/test_sources_<slug>.py` con su `SourceContract` (+ tests de lo particular). La primera pasada crea
      `<expected>.expected.json`: **revísalo campo a campo contra la página guardada**, es lo que afirmas que da la fuente. Con
      muchos elementos por página, `limit = 10` en la batería para que se pueda revisar; lo raro, en tests propios.
   5. `make dry S=<slug>` contra la web real: tiene que dar lo mismo que los tests.
4. Si hay fuentes que se solapan, un test que guarde las respuestas de las dos y compruebe que lo mismo sale una vez
   (`references/recetas.md`, apartado 15).
5. **Documenta** cada fuente en la tabla «Fuentes» de `AGENTS.md` y las descartadas, con el motivo, en «Fuera, y por qué».
6. `make test` y `make check` en verde.

Con cuatro fuentes o más puedes repartirlas entre subagentes en paralelo (cada uno escribe solo su `sources/<slug>.py`, sus
fixtures y su test; el registro y el esquema los tocas tú). Dale a cada uno la carpeta del proyecto, el slug, sus URLs, su
carpeta del reconocimiento, la parte del esquema que le toca y `references/recetas.md`.

## Fase 4 · Prueba real

- `make scrape S=<slug>` para cada fuente (respeta su intervalo; `--force` solo si hace falta repetir). Mira los números: leídos,
  nuevos, actualizados (y cuántos de ellos se han juntado con lo de otra fuente), no válidos (con ejemplos) y campos que el
  esquema no conoce.
- Si hay fuentes que se solapan, comprueba que lo mismo sale una vez con dos fuentes (panel: «en más de una fuente»). Si no se
  junta nada, revisa `dedup_key`; si se juntan cosas distintas, hazla más estricta y `.venv/bin/python manage.py reparse --rebuild --yes`.
- `make run` y comprueba `/`, una ficha, `/api/items` con un filtro y `/panel/`. Para entrar en el panel sin preguntas:
  `DJANGO_SUPERUSER_PASSWORD=<clave> .venv/bin/python manage.py createsuperuser --noinput --username admin --email admin@example.com`
  (dile la clave a la persona). Si tienes navegador, míralo; si no, pide las páginas y comprueba el HTML. Para el servidor por su
  PID al acabar.

## Fase 5 · Entrega

Resume en pocas líneas: qué fuentes entran y cómo se lee cada una; qué datos da cada una (y cuáles no); qué se ha verificado
contra la web real y qué no (bloqueos, lo que necesita clave, lo que no se pudo probar); las fuentes descartadas y por qué; cómo
arrancarlo (`make run`, `make worker` con `CRAWL_ENABLED=true` para que rastree solo) y qué falta para producción
(`references/operacion.md`). No hagas commit ni `git init` sin que te lo pidan: ofrécelo.

## Referencias

| Fichero | Cuándo leerlo |
|---|---|
| `references/reconocimiento.md` | Fase 1: veredictos, antibots, robots.txt, condiciones, datos personales y alternativas a las fuentes protegidas |
| `references/esquema.md` | Fase 2: columnas, campos propios, filtros, reglas de mezcla, `dedup_key` e `in_scope` por dominio |
| `references/recetas.md` | Fase 3: código de cada tipo de fuente (API, cursor, feed, HTML, listado + ficha, JSON incrustado, navegador, Shopify, WordPress, ATS, elementos sin id) y sus tests |
| `references/arquitectura.md` | Para entender o ampliar el motor: de dónde sale cada pieza, flujo de datos y decisiones |
| `references/operacion.md` | Producción: Postgres, Redis, worker, Docker, cargas completas, salud, avisos y lo que se dejó fuera a propósito |

Para añadir una fuente más tarde a un agregador ya creado: el skill `agregar-fuente` de este mismo plugin.
