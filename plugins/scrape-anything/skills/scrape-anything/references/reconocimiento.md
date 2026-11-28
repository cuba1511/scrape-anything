# Reconocimiento: qué se puede rastrear y cómo

Cómo leer el informe de `scripts/recon.py`, qué significa cada veredicto y qué decidir con cada fuente.

## Índice

1. [Cómo funciona recon.py](#1-cómo-funciona-reconpy)
2. [Veredictos y qué hacer](#2-veredictos-y-qué-hacer)
3. [Protecciones antibots](#3-protecciones-antibots)
4. [robots.txt](#4-robotstxt)
5. [Condiciones, datos personales y reutilización](#5-condiciones-datos-personales-y-reutilización)
6. [Alternativas para una fuente protegida](#6-alternativas-para-una-fuente-protegida)
7. [Elegir cómo leer cada fuente](#7-elegir-cómo-leer-cada-fuente)
8. [Cómo contárselo a la persona](#8-cómo-contárselo-a-la-persona)

## 1. Cómo funciona recon.py

```bash
python3 scripts/recon.py --out recon/ URL1 URL2 ...     # o --file urls.txt (una por línea, # para comentarios)
  --render              # además, pinta la página con Chromium (Playwright) y apunta las llamadas JSON que hace
  --check-disallowed    # pide una vez lo que robots.txt no permite (solo si la persona ha decidido usarla igualmente)
  --bot-name X --contact URL   # User-Agent «X/1.0 (+URL)»: por defecto uno genérico, ScrapeAnythingBot/1.0 (source check)
  --delay 1.5           # segundos entre peticiones al mismo host (manda el Crawl-delay si es mayor, hasta 30 s)
  --no-sitemap          # no mirar el sitemap
```

`--render` necesita Playwright en el Python con el que lo lances. Sin instalar nada global, en un entorno aparte:
`python3 -m venv /tmp/pw && /tmp/pw/bin/pip install playwright==1.64.1 && /tmp/pw/bin/playwright install chromium` y luego
`/tmp/pw/bin/python scripts/recon.py --render --out recon <url>` (o, ya con el proyecto creado, `pip install -r requirements-browser.txt`
en su `.venv`). Si falta, el informe lo dice en la sección «Render» y lo demás sale igual.

Por cada URL: robots.txt (RFC 9309 con comodines `*` y `$`; una vez por web), una sola petición a la página sin reintentos,
detección de protección y de login, y extracción de lo que trae (API JSON, feed, sitemap, JSON-LD, estado incrustado, listas de
elementos dentro de ese JSON con sus claves y un ejemplo, plataforma, paginación, bloques repetidos del HTML, importes en el texto
y enlaces a condiciones o a una API). Solo biblioteca estándar.

Con una URL de API o de feed (sin HTML del que sacar enlaces), mira además la portada de esa web una vez, respetando robots.txt,
para enseñar sus enlaces a condiciones, API o feeds (`--no-homepage` para no hacerlo).

Salida: `report.md` (para leer), `report.json` (lo mismo para un programa) y, por URL, `NN-host-ruta/` con `headers.json`,
`response.(html|json|xml)`, `jsonld.json`, `embedded-<nombre>.json`, `items.json` (las listas candidatas) y, con `--render`,
`rendered.html` y `xhr.json`. Las respuestas guardadas sirven para la fase 2, pero los fixtures de los tests se guardan con
`manage.py capture_page` (anonimiza).

## 2. Veredictos y qué hacer

| Veredicto | Significa | Qué hacer |
|---|---|---|
| ✅ API JSON | La URL devuelve JSON. `items.json` dice dónde está la lista y la paginación | Receta 2, 3 o 4 |
| ✅ Feed RSS/Atom | XML de un feed | Receta 5. Suele traer poco: mira si la ficha trae más (`details`) |
| ✅ Datos estructurados | HTML con JSON-LD o estado incrustado (`__NEXT_DATA__`, `window.__X__`, `application/json`) con los datos | Receta 8 o 9: más estable que los selectores |
| ✅ HTML de servidor | Texto de sobra en el HTML; «bloques repetidos» sugiere el selector de las tarjetas | Receta 6 (o 7 con ficha) |
| ⚠️ Se pinta en el navegador | El HTML viene casi vacío (aplicación de una sola página) | Repite con `--render`: si hay llamadas JSON, úsalas (receta 2/3); si no, receta 10 |
| ⛔ Protegida (antibots) | 401/403/429/451, página de desafío o captcha | Fuera. Apartado 6 |
| ⛔ Pide iniciar sesión | Redirige a un login o la página es un formulario de acceso | Fuera (no se usan cuentas ni contraseñas de nadie). Apartado 6 |
| ⛔ robots.txt no lo permite | La ruta está excluida para nuestro robot o para todos | Por defecto fuera; decide la persona (apartado 4) |
| ℹ️ Sitemap | La URL es un sitemap | Útil para descubrir fichas, no como listado de novedades |
| ❌ Error | DNS, tiempo agotado, 404, 5xx | Revisa la URL; si es un 5xx puntual, repite más tarde una vez |

Notas que conviene mirar aunque el veredicto sea ✅:
- «X delante: ahora deja pasar, pero puede bloquear con más volumen»: hay un antibots que de momento no ha saltado. Ritmo bajo
  (`request_delay` alto, `min_interval_hours` holgado) y vigila el panel: si empieza a bloquear, la fuente se pausa sola.
- «robots.txt pide N s entre peticiones (Crawl-delay)»: `request_delay = N` como mínimo.
- «robots.txt excluye a agentes de IA»: la web no quiere que la lean robots de IA. JobRadar descartó Tecnoempleo por esto; para un
  agregador que alimenta un producto con IA, es motivo para dejarla fuera o preguntar.
- «Pide no indexar»: no prohíbe leer, pero dice que no quiere aparecer en buscadores: no publiques sus fichas en páginas indexables.
- «Hay reCAPTCHA en la página (puede ser de un formulario)»: si la página trae los datos, no es un bloqueo.

## 3. Protecciones antibots

Lo que detecta recon.py y lo que hace la plantilla con ello (`SourceHttp`, `BrowserClient`):

| Proveedor | Cómo se nota | Página de bloqueo |
|---|---|---|
| Cloudflare | `cf-ray`, `server: cloudflare`, cookie `__cf_bm` | «Just a moment…», `_cf_chl_opt`, `cf-mitigated: challenge` |
| DataDome | `x-datadome`, cookie `datadome` | 403 con `captcha-delivery.com` |
| Akamai Bot Manager | cookies `_abck`, `bm_sz`; `server: AkamaiGHost` | 403 «Access Denied», «Reference #…» |
| PerimeterX / HUMAN | cookies `_px3`, `_pxvid`; `_pxAppId` | `px-captcha`, «Press & Hold» |
| Imperva / Incapsula | cookies `visid_incap_`, `incap_ses_` | `_Incapsula_Resource`, «Incapsula incident ID» |
| Kasada, AWS WAF, Sucuri, Vercel, DDoS-Guard | sus cabeceras y cookies | su página de desafío |

Que el proveedor esté delante no es un bloqueo (Cloudflare sirve medio internet). Es bloqueo cuando la respuesta **es** su página
de desafío o un 401/403/429. Ojo con dos falsos positivos que la plantilla ya evita: Cloudflare inyecta
`/cdn-cgi/challenge-platform/` también en páginas buenas, y un reCAPTCHA en un formulario de contacto no es un bloqueo.

**Por qué no se esquiva.** Una protección antibots es la web diciendo que no quiere robots, con medios técnicos. Saltarla
(User-Agent de navegador, navegadores «sigilosos», proxies residenciales rotativos, servicios que resuelven captchas o «desbloquean»)
va contra lo que pide la web, suele incumplir sus condiciones, puede tener consecuencias legales según el país y el uso, y es una
carrera que se pierde: cada cambio del antibots rompe la fuente. JobRadar lo dejó escrito: «Un 403, un 429 o una página antibots
significan no: la fuente queda en pausa 24 h, sin reintentos ni rodeos», y descartó Indeed, Glassdoor y los servicios de scraping
por eso. Este skill sigue esa regla: no construyas rodeos aunque se pidan; explica por qué y ofrece las alternativas del apartado 6.
(Rentadar llegó a usar un navegador remoto de pago para portales con DataDome; es una decisión de negocio y legal de esa persona,
fuera de lo que hace esta plantilla.)

## 4. robots.txt

recon.py lo lee como manda la RFC 9309: el grupo de nuestro robot si lo hay (si no, el de `*`), la regla más larga gana y, a
igual longitud, `Allow`. Sin robots.txt (404) no hay límites; si robots.txt no responde (5xx o sin conexión), la RFC pide asumir
que no se permite nada hasta que responda.

robots.txt es una petición, no una barrera: por eso es una decisión de la persona, informada. Por defecto, lo que excluye queda
fuera. Si decide usarlo (JobRadar usó LinkedIn «porque se pidió, al ritmo más bajo y solo para uso personal»):
1. Que lo diga explícitamente, sabiendo qué dice robots.txt y para qué uso es.
2. `recon.py --check-disallowed <url>` para ver qué trae.
3. Ritmo mínimo (`min_interval_hours` alto, `request_delay` alto) y `access_note` con la decisión, la fecha y el motivo.
4. Fila en la tabla «Fuentes» de `AGENTS.md` con «robots.txt lo prohíbe; se usa porque…».
Nunca para un producto público o comercial sin permiso de la web.

## 5. Condiciones, datos personales y reutilización

Antes de dar una fuente por buena, mira (recon.py lista los enlaces a «condiciones», «aviso legal», «API», «developers»):

- **Condiciones de uso**: si prohíben el acceso automatizado, la extracción o la reutilización comercial, apúntalo. Muchas APIs
  públicas ponen condiciones claras (citar y enlazar, no revender, no pasar a otros agregadores, quitar lo que ya no publican):
  cúmplelas y escríbelas en `access_note`. JobRadar descartó fuentes por esto (Hacker News, Get on Board) y se quedó otras por
  lo contrario (Himalayas permite mostrarlas con enlace y cita).
- **Uso personal vs. producto**: lo que vale para uso personal puede no valer para una web pública o de pago. Si es un producto,
  sé conservador y propón pedir permiso a las fuentes importantes.
- **Datos personales** (RGPD en Europa; en Perú, Ley 29733): no guardes nombre, teléfono ni correo de particulares aunque la
  página los traiga (Rentadar no guarda nada de un particular y quita teléfonos de las descripciones). De una empresa o
  profesional, su nombre comercial sí.
- **Reutilización del contenido**: enlaza siempre al original (la plantilla lo hace en cada ficha). No republiques fotos ni
  descripciones completas de terceros en páginas públicas si las condiciones no lo permiten; JobRadar las deja en `noindex` y solo
  indexa páginas propias con cifras.

Si la página de condiciones responde 403 o no se deja leer, no insistas ni la rodees (es otro «no»): usa un extracto del buscador
o pídele a la persona que la mire, y apunta en `access_note` de dónde sale lo que dices y la fecha.

Esto no es asesoramiento legal: si el proyecto es comercial y depende de una fuente, que lo revise alguien que sepa del tema.

## 6. Alternativas para una fuente protegida

En este orden:
1. **API oficial o de partners** (busca «API», «developers», «partners», «afiliados» en la web y en el informe). Muchas webs que
   bloquean el scraping tienen una API con clave gratuita o un programa de afiliados con feed de datos.
2. **Feed RSS/Atom, sitemap de fichas o exportación** que la propia web ofrece.
3. **Otra fuente con lo mismo**: un portal que agrega a esa web con condiciones claras, o la fuente original (el ATS de una
   empresa en vez del portal de empleo, el BOE en vez de un portal de subastas).
4. **Pedir permiso**: un correo a la web explicando el uso; si lo dan, se apunta en `access_note` con la fecha.
5. **Carga manual**: el admin (`/admin/catalog/item/`) o un comando que importe un CSV que la persona baje a mano. JobRadar lo
   hace con «Añadir una oferta a mano».
6. **Dejarla fuera**, apuntada en «Fuera, y por qué» de `AGENTS.md` para no repetir la investigación.

## 7. Elegir cómo leer cada fuente

De lo más estable y barato a lo menos:
1. API pública o feed (JSON o XML pensados para programas).
2. La API que llama la página (`--render` → «La página llama a N URL(s) que devuelven JSON»). Es de la web: comprueba que robots.txt
   no excluye esa ruta y que las condiciones no lo prohíben; puede cambiar sin aviso.
3. JSON incrustado en el HTML del servidor o JSON-LD.
4. HTML de servidor con selectores.
5. Navegador (Playwright): lo más lento y frágil. Solo si no hay nada de lo anterior.

Y si la ficha trae datos que el listado no (descripción, características): listado + ficha (`details`), pidiendo la ficha solo
de lo nuevo o cambiado.

## 8. Cómo contárselo a la persona

Una tabla corta (fuente, veredicto, cómo se leería, datos que trae, notas), una línea por cada ⛔ con su motivo y sus
alternativas, y la pregunta: qué fuentes entran. Sin jerga innecesaria: «la web tiene una protección contra robots (DataDome) y
nos ha devuelto su página de verificación» se entiende mejor que «403 con captcha-delivery».
