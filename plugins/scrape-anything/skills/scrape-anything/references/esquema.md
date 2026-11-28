# El esquema: qué datos, cómo se juntan y qué entra

Todo lo que depende del dominio vive en `catalog/schema.py`. De ahí salen la normalización al guardar, la mezcla entre fuentes,
los filtros de la web y la API, la ficha y el admin. Cambiarlo no necesita migración: `.venv/bin/python manage.py reparse` vuelve a
leer lo guardado con el esquema nuevo.

## Índice

1. [Columnas comunes y campos propios](#1-columnas-comunes-y-campos-propios)
2. [Field: tipo, filtro, mezcla](#2-field-tipo-filtro-mezcla)
3. [dedup_key: cuándo dos apariciones son lo mismo](#3-dedup_key)
4. [in_scope: qué entra](#4-in_scope)
5. [Ejemplos por dominio](#5-ejemplos-por-dominio)
6. [Cómo proponerlo y preguntarlo](#6-cómo-proponerlo-y-preguntarlo)

## 1. Columnas comunes y campos propios

`catalog.Item` ya tiene, como columnas: `title`, `url`, `description_html`/`description_text`, `image_url`, `price` + `currency`
(el más bajo entre sus fuentes), `location`, `category`, `tags`, `published_at`, `first_seen_at`, `last_seen_at`, `expires_at`,
`is_active`. En `RawItem` se rellenan con los argumentos del mismo nombre.

`CORE_FIELDS` dice cuáles tienen sentido en este dominio (`{"price", "image_url", "location", "category", "description", "tags"}`):
los que no estén no se enseñan ni se filtran (un agregador de noticias no tiene precio).

Lo demás son **campos propios**, en `FIELDS`, que se guardan en `Item.attributes` (JSON). Regla para elegir:
- Lo que la persona quiere filtrar o comparar → campo propio con filtro.
- Lo que solo se enseña en la ficha → campo propio sin filtro.
- Lo que solo sirve para juntar duplicados (un UPC, una referencia) → campo propio sin filtro, usado en `dedup_key`.
- Lo que no ha pedido nadie → no se guarda (siempre queda en `Appearance.raw` si hiciera falta después).

Si un campo propio se filtra mucho sobre muchos datos (cientos de miles), se puede pasar a columna con una migración más adelante.

Límites al guardar: `title` 300 caracteres, campos propios de texto 500, etiquetas 60 (hasta 20), listas 30 elementos. Si el dato
principal es un texto largo (una cita, una reseña), va entero en la descripción (`"description"` en `CORE_FIELDS`) y el título es
su principio.

## 2. Field: tipo, filtro, mezcla

```python
Field("rooms", "Habitaciones", kind="int", filter="range", merge="first", unit="hab.", in_card=True)
```

| Atributo | Valores | Para qué |
|---|---|---|
| `kind` | `text`, `int`, `decimal`, `bool`, `date`, `datetime`, `list`, `url` | Cómo se normaliza: «3 hab.» → 3, «1.250,5» → 1250.5, «sí» → True, fechas a ISO, listas sin repetidos |
| `filter` | `""`, `choice`, `range`, `contains`, `bool` | Cómo se filtra en la web y la API: `?campo=valor`, `?campo_min=&campo_max=`, `?campo=texto`, `?campo=1` |
| `merge` | `first`, `latest`, `longest`, `max`, `min`, `union` | Si dos fuentes lo dan distinto: manda la primera (y rellena si faltaba), la última, el texto más largo, el mayor, el menor, o se juntan las listas |
| `unit` | texto | Para enseñarlo: «m²», «€/mes», «★» |
| `in_card` | bool | Sale en la tarjeta del listado (siempre sale en la ficha) |

Criterios de mezcla habituales: datos fijos del elemento (superficie, año, marca) → `first`; datos que cambian (disponibilidad,
existencias, estado) → `latest`; valoraciones o número de opiniones → `max`; etiquetas, tecnologías, características → `union`.

`choice` enseña un desplegable con los valores que hay (hasta 300): úsalo para campos con pocos valores distintos (tipo,
modalidad, disponibilidad). Para texto libre, `contains`. Los valores vacíos no se guardan.

Para un `choice`, fija en el esquema los valores canónicos (en un comentario o una constante: `remoto | híbrido | presencial`) y
que cada fuente traduzca los suyos en `parse` («Full-Time» y «Jornada completa» → `jornada completa`). Si no, con dos fuentes el
desplegable mezcla idiomas y variantes de lo mismo. Lo que una fuente no permita traducir con seguridad, vacío.

## 3. dedup_key

```python
def dedup_key(item) -> str | None:
    """Lo que hace que dos apariciones de fuentes distintas sean el mismo elemento. None: no se junta con nada de otra fuente."""
```

`item` es un `NormalizedItem` ya limpio (`title`, `url`, `price`, `currency`, `location`, `category`, `attributes`...). La huella
es `sha1("k:" + clave)`; sin clave, `sha1("s:<fuente>:<id>")`, así que lo que no tiene clave nunca se mezcla. La misma aparición
(fuente + id) siempre vuelve a su elemento aunque la clave cambie.

Cómo elegirla, de mejor a peor:
1. **Un identificador común**: ISBN/EAN/UPC, referencia catastral, VIN, código de la oferta en el ATS, URL canónica de la
   empresa. `return f"isbn:{key_text(isbn)}" if isbn else None`.
2. **Varios campos normalizados que juntos identifican**: empresa + puesto + ciudad (JobRadar); dirección + m² + planta;
   recinto + fecha + título. Usa `key_text()` (minúsculas, sin tildes ni signos) en cada uno y redondea números (m² a la unidad).
3. **Nada**: si no hay un criterio fiable, `return None`. Mejor ver un duplicado que mezclar dos cosas distintas: un comprador que
   ve un piso con los datos de otro pierde la confianza en todo.

Reglas que vienen de JobRadar: sin empresa conocida no se junta (dos «Administrativo» de empresas sin nombre no son lo mismo); la
misma vacante para EE. UU. y para Europa son dos (cada una con su formulario): mete en la clave lo que las distingue para el usuario.

Si cambias `dedup_key` con datos ya guardados: `.venv/bin/python manage.py reparse --rebuild --yes` rehace el catálogo desde lo guardado y
vuelve a agrupar. Comprueba después en el panel cuántos hay «en más de una fuente».

## 4. in_scope

```python
def in_scope(item) -> tuple:
    if item.price is not None and item.price < 1000:
        return False, f"precio {item.price} demasiado bajo: probablemente no es una venta"
    return True, ""
```

Lo que no entra no se guarda y se cuenta en cada rastreo como «fuera de ámbito» con ejemplos del motivo (panel y admin del
rastreo). Úsalo para lo que la persona no quiere ver nunca (otro país, otra categoría, alquileres en un agregador de venta) y no
para filtros que el usuario querría quitar: eso es un filtro de la web.

## 5. Ejemplos por dominio

**Inmobiliario (venta)**
```python
FIELDS = (
    Field("surface_m2", "Superficie", kind="decimal", filter="range", unit="m²", in_card=True),
    Field("rooms", "Habitaciones", kind="int", filter="range", in_card=True),
    Field("bathrooms", "Baños", kind="int", filter="range"),
    Field("property_type", "Tipo", filter="choice"),
    Field("floor", "Planta", kind="int"),
    Field("elevator", "Ascensor", kind="bool", filter="bool"),
    Field("advertiser_type", "Anunciante", filter="choice", merge="latest"),   # particular | agencia | banco (sin datos personales)
)
CORE_FIELDS = {"price", "image_url", "location", "description"}
def dedup_key(item):   # Mismo sitio, misma superficie y mismas habitaciones (Rentadar agrupa así en `Home`)
    place, m2, rooms = key_text(item.location), item.attributes.get("surface_m2"), item.attributes.get("rooms")
    return f"{place}|{round(m2)}|{rooms}" if place and m2 and rooms is not None else None
```

**Empleo**
```python
FIELDS = (
    Field("company", "Empresa", filter="contains", in_card=True),
    Field("workplace", "Modalidad", filter="choice", merge="latest", in_card=True),   # remoto | híbrido | presencial
    Field("seniority", "Nivel", filter="choice"),
    Field("salary_min", "Salario mínimo", kind="int", filter="range", unit="€/año"),
    Field("skills", "Tecnologías", kind="list", merge="union"),
)
CORE_FIELDS = {"location", "category", "description", "tags"}
def dedup_key(item):
    company, title = key_text(item.attributes.get("company")), key_text(item.title)
    return f"{company}|{title}|{key_text(item.location) or 'remoto'}" if company and title else None
```

**Productos y precios**
```python
FIELDS = (
    Field("brand", "Marca", filter="choice", in_card=True),
    Field("ean", "EAN"),
    Field("availability", "Disponibilidad", filter="choice", merge="latest"),
    Field("rating", "Valoración", kind="decimal", filter="range", merge="max", unit="★"),
)
CORE_FIELDS = {"price", "image_url", "category", "description"}
def dedup_key(item):
    ean = key_text(item.attributes.get("ean"))
    return f"ean:{ean}" if ean else None
```
El precio del elemento es el más bajo entre sus fuentes y la ficha enseña el de cada una: es el comparador.

**Eventos**
```python
FIELDS = (
    Field("starts_at", "Empieza", kind="datetime", filter="range", in_card=True),
    Field("venue", "Lugar", filter="contains", in_card=True),
    Field("organizer", "Organiza"),
    Field("free", "Gratis", kind="bool", filter="bool"),
)
def dedup_key(item):
    starts, venue = item.attributes.get("starts_at"), key_text(item.attributes.get("venue"))
    return f"{starts[:16]}|{venue}|{key_text(item.title)[:60]}" if starts and venue else None
```
Pon `expires_at` = fin del evento en `parse`: `expire_stale` lo retira solo cuando pasa.

**Noticias y artículos**: `CORE_FIELDS = {"image_url", "category", "description", "tags"}`, campos `author` (texto),
`section` (choice); `dedup_key` con la URL canónica (`key_text` de host + ruta) o `None`.

## 6. Cómo proponerlo y preguntarlo

1. Con lo que trae cada fuente (fase 1), haz la matriz campo × fuente: qué clave o selector da cada campo en cada fuente, o «—».
2. Marca qué es columna común y qué campo propio, con su tipo y su filtro.
3. Propón `dedup_key` con un ejemplo real de las respuestas guardadas («el mismo libro sale en las dos con el mismo ISBN») y di qué
   pasa si no hay clave.
4. Pregunta: «¿Qué datos quieres? Puedes decirlo en general o por fuente». Lo que pida y no dé ninguna fuente, dilo: no se inventa.
5. Con la respuesta, escribe `catalog/schema.py` y repasa que cada clave de `attributes` de cada fuente está en `FIELDS` (la
   batería de contrato lo comprueba).
