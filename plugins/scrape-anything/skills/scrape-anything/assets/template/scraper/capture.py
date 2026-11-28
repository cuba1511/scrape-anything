"""Respuestas reales para los tests de las fuentes (scraper/tests/fixtures/<fuente>/), sin datos de contacto.

    anonymize(text, redact_keys)   emails, teléfonos (en JSON, en atributos, enlaces tel: y WhatsApp), claves de API de Google y las
                                   claves que se pidan (de un JSON o un atributo HTML)
    save_fixture(slug, name, text) la guarda en fixtures/<fuente>/ (con gzip si pasa de 200 KB)

Lo usa `manage.py capture_page`. Los nombres de personas no se detectan solos: el comando avisa de las claves que parecen de
contacto y hay que revisar la página antes de subirla (`--redact clave` las vacía).
"""

import gzip
import os
import re
from collections import Counter
from typing import Iterable, Tuple

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests", "fixtures")
GZIP_ABOVE = 200 * 1024
FAKE_EMAIL = "anonimo@example.com"
FAKE_PHONE = "000000000"
FAKE_API_KEY = "clave-de-api-anonimizada"

_Q = r'(?:\\*"|&quot;)'  # Comillas de un JSON tal cual, escapadas dentro de JSON.parse("...") o como entidades en un atributo
_PHONE_KEY = r"[\w-]*(?:phone|telefono|teléfono|mobile|movil|móvil|celular|cell|whatsapp|fax)[\w-]*"
_PHONE_JSON = re.compile(rf'({_Q}{_PHONE_KEY}{_Q}\s*:\s*{_Q})([^"\\&]*\d[^"\\&]*)({_Q})', re.IGNORECASE)
_PHONE_JSON_NUMBER = re.compile(rf'({_Q}{_PHONE_KEY}{_Q}\s*:\s*)(\+?\d[\d\s-]{{5,}}\d)', re.IGNORECASE)
_PHONE_ATTRIBUTE = re.compile(r'(\b[\w-]*(?:phone|telefono|mobile|movil|celular|cell|whatsapp)[\w-]*=")([^"]*\d[^"]*)(")', re.IGNORECASE)
_JSON_TEXT = r'((?:[^"\\&]|\\{1,2}u[0-9a-fA-F]{4}|&(?!quot;)#?\w+;)*)'
_TEL_LINK = re.compile(r"(tel:)\+?[\d\s().-]{6,}", re.IGNORECASE)
_WHATSAPP = re.compile(r"((?:wa\.me/|whatsapp\.com/send\?phone=)\+?)\d{6,}", re.IGNORECASE)
_GOOGLE_API_KEY = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?!(?:png|jpe?g|webp|svg|gif|css|js)\b)[A-Za-z]{2,}")
# Solo claves con un texto como valor ("contactName": "Ana"): si el valor es un objeto, lo que importa son sus claves de dentro
_CONTACT_KEY = re.compile(rf'{_Q}([\w-]*(?:contact|contacto|agent|agente|owner|propietario|nombre|firstname|lastname|author|autor)[\w-]*){_Q}\s*:\s*{_Q}',
                          re.IGNORECASE)


def anonymize(text: str, redact_keys: Iterable[str] = ()) -> Tuple[str, Counter]:
    """El texto sin datos de contacto y cuántos cambios de cada tipo se han hecho."""
    counts = Counter()

    def sub(pattern, replacement, value, label):
        value, n = pattern.subn(replacement, value)
        counts[label] += n
        return value

    text = sub(_PHONE_JSON, rf"\g<1>{FAKE_PHONE}\g<3>", text, "teléfonos en JSON")
    text = sub(_PHONE_JSON_NUMBER, rf"\g<1>{FAKE_PHONE}", text, "teléfonos en JSON")
    text = sub(_PHONE_ATTRIBUTE, rf"\g<1>{FAKE_PHONE}\g<3>", text, "teléfonos en atributos")
    text = sub(_TEL_LINK, rf"\g<1>{FAKE_PHONE}", text, "enlaces tel:")
    text = sub(_WHATSAPP, rf"\g<1>{FAKE_PHONE}", text, "enlaces de WhatsApp")
    text = sub(_EMAIL, FAKE_EMAIL, text, "emails")
    text = sub(_GOOGLE_API_KEY, FAKE_API_KEY, text, "claves de API")
    for key in redact_keys:
        in_json = re.compile(rf'({_Q}{re.escape(key)}{_Q}\s*:\s*{_Q}){_JSON_TEXT}({_Q})')
        text = sub(in_json, r"\g<1>Anónimo\g<3>", text, f"clave {key}")
        in_attribute = re.compile(rf'(\b{re.escape(key)}=")([^"]*)(")')
        text = sub(in_attribute, r"\g<1>Anónimo\g<3>", text, f"clave {key}")
    return text, counts


_CONTACT_TAG = re.compile(r"<([\w:-]*(?:contact|contacto|author|autor|owner|propietario|agent|agente|nombre|creator)[\w:-]*)[\s>]",
                          re.IGNORECASE)


def contact_keys(text: str) -> list:
    """Claves de JSON (con un texto como valor) y etiquetas XML que parecen llevar nombres de personas, para revisarlas."""
    return sorted(set(_CONTACT_KEY.findall(text)) | set(_CONTACT_TAG.findall(text)))


def save_fixture(slug: str, name: str, text: str, root: str = FIXTURES) -> str:
    """La guarda en fixtures/<slug>/<name> (.gz si pasa de 200 KB). Devuelve la ruta."""
    folder = os.path.join(root, slug)
    os.makedirs(folder, exist_ok=True)
    data = text.encode("utf-8")
    if len(data) > GZIP_ABOVE and not name.endswith(".gz"):
        name += ".gz"
    path = os.path.join(folder, name)
    if name.endswith(".gz"):
        with gzip.open(path, "wb") as handle:
            handle.write(data)
    else:
        with open(path, "wb") as handle:
            handle.write(data)
    return path


def read_fixture(path: str) -> bytes:
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as handle:
            return handle.read()
    with open(path, "rb") as handle:
        return handle.read()
