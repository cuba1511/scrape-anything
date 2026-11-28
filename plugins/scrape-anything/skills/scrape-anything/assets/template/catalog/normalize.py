"""Limpieza común: texto, enlaces, HTML, números, fechas y claves para comparar. Funciones puras, sin Django ni BD."""

import html
import re
import unicodedata
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime

import nh3
from bs4 import BeautifulSoup

ALLOWED_TAGS = {"p", "br", "ul", "ol", "li", "strong", "b", "em", "i", "a", "h2", "h3", "h4", "h5", "blockquote", "code", "pre",
                "table", "thead", "tbody", "tr", "th", "td", "span", "div", "hr"}
_SPACES = re.compile(r"\s+")
_NOT_KEY = re.compile(r"[^0-9a-z]+")
_NUMBER = re.compile(r"[-+]?\d[\d.,'\s  ]*")
_TRUE = {"1", "true", "yes", "y", "si", "sí", "s", "on", "verdadero"}
_FALSE = {"0", "false", "no", "n", "off", "falso"}
CURRENCY_SYMBOLS = (("US$", "USD"), ("R$", "BRL"), ("S/.", "PEN"), ("S/", "PEN"), ("€", "EUR"), ("£", "GBP"), ("¥", "JPY"),
                    ("₹", "INR"), ("$", "USD"))
CURRENCY_CODES = re.compile(r"\b(EUR|USD|GBP|PEN|MXN|COP|CLP|ARS|BRL|CHF|JPY|CAD|AUD|INR|PLN|SEK|NOK|DKK|CZK|HUF|RON|UYU|BOB|PYG|DOP|CRC|GTQ)\b",
                            re.IGNORECASE)


def clean_text(value) -> str:
    """Texto de una línea: sin etiquetas, sin entidades y con los espacios juntos."""
    if value is None:
        return ""
    text = str(value)
    if "<" in text and ">" in text:
        text = BeautifulSoup(text, "html.parser").get_text(" ")
    return _SPACES.sub(" ", html.unescape(text)).strip()


def fold(value) -> str:
    """Para buscar y comparar: minúsculas y sin tildes («Ingeniería» → «ingenieria»)."""
    text = unicodedata.normalize("NFKD", clean_text(value))
    return "".join(char for char in text if not unicodedata.combining(char)).lower()


def key_text(value) -> str:
    """Para las claves de deduplicación: `fold` y solo letras y números («Acme, S.L.» → «acme s l»)."""
    return _SPACES.sub(" ", _NOT_KEY.sub(" ", fold(value))).strip()


def safe_url(value) -> str:
    """Solo http(s), sin espacios. Vacío si no es un enlace."""
    url = str(value or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    if not re.match(r"^https?://[^\s/$.?#][^\s]*$", url, re.IGNORECASE):
        return ""
    return url[:1000]


def sanitize_html(value) -> str:
    """HTML de terceros, sin scripts ni estilos ni atributos peligrosos. Los enlaces salen con nofollow."""
    if not value:
        return ""
    return nh3.clean(str(value), tags=ALLOWED_TAGS, attributes={"a": {"href", "title"}}, url_schemes={"http", "https", "mailto"},
                     link_rel="nofollow noopener noreferrer").strip()


def html_to_text(value) -> str:
    if not value:
        return ""
    return _SPACES.sub(" ", BeautifulSoup(str(value), "html.parser").get_text(" ")).strip()


def looks_like_html(value) -> bool:
    return bool(re.search(r"<(p|br|div|ul|li|strong|b|em|h\d|span|a|table)\b", str(value or ""), re.IGNORECASE))


def parse_number(value, decimal: str | None = None) -> Decimal | None:
    """Un número escrito como sea: 1250, "1.250", "1,250.50", "1.250,50 €", "S/ 1,250,000.50", "12 500".

    `decimal` es el separador decimal de la fuente ("," en España, "." en el mundo anglosajón y Perú). Si no se dice y solo hay un
    separador seguido de exactamente tres cifras («1.250», «1,250»), se toma como de miles: es lo normal en precios.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    match = _NUMBER.search(str(value))
    if not match:
        return None
    text = re.sub(r"[\s  ']", "", match.group(0)).rstrip(".,")
    sign = "-" if text.startswith("-") else ""
    text = text.lstrip("+-")
    if decimal not in (",", "."):
        decimal = _guess_decimal(text)
    thousands = "." if decimal == "," else ","
    text = text.replace(thousands, "")
    if decimal == "," and text.count(",") == 1:
        text = text.replace(",", ".")
    elif text.count(".") > 1 or text.count(",") > 0:
        return None
    try:
        return Decimal(sign + text) if text else None
    except InvalidOperation:
        return None


def _guess_decimal(text: str) -> str:
    if "," in text and "." in text:
        return "," if text.rfind(",") > text.rfind(".") else "."
    for separator in (",", "."):
        if separator in text:
            if text.count(separator) > 1:
                return "." if separator == "," else ","  # Repetido: es el de miles
            decimals = len(text) - text.rfind(separator) - 1
            if decimals == 3:
                return "." if separator == "," else ","  # «1.250» y «1,250»: miles
            return separator
    return "."


def parse_money(value, decimal: str | None = None, default_currency: str = "") -> tuple:
    """(importe, moneda) de un texto como "£51.77", "1.250.000 €", "S/ 350,000" o "USD 1,200". (None, moneda) si no hay número."""
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return parse_number(value), default_currency
    text = str(value or "")
    currency = ""
    code = CURRENCY_CODES.search(text)
    if code:
        currency = code.group(1).upper()
    else:
        for symbol, iso in CURRENCY_SYMBOLS:
            if symbol in text:
                currency = iso
                break
    return parse_number(text, decimal), currency or default_currency


def to_decimal(value, decimal: str | None = None) -> Decimal | None:
    return parse_number(value, decimal)


def to_int(value) -> int | None:
    number = parse_number(value)
    if number is None:
        return None
    try:
        return int(number)
    except (OverflowError, ValueError):
        return None


def to_float(value) -> float | None:
    number = parse_number(value)
    return float(number) if number is not None else None


def to_bool(value) -> bool | None:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = fold(value)
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return None


def to_datetime(value) -> datetime | None:
    """Fechas como las den las fuentes: datetime, date, ISO 8601, timestamp (s o ms). Siempre con zona (UTC si no la trae)."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt_timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=dt_timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if number <= 0:
            return None
        if number > 10_000_000_000:  # Milisegundos
            number /= 1000
        try:
            return datetime.fromtimestamp(number, tz=dt_timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if re.fullmatch(r"\d{9,13}", text):
        return to_datetime(int(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:  # RFC 2822, la de los feeds RSS: "Mon, 01 Jan 2024 10:00:00 GMT"
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
        if parsed is None:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt_timezone.utc)


def to_list(value) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple, set)):
        return [item for item in value if item not in (None, "")]
    return [value]


def unique(items) -> list:
    return list(dict.fromkeys(items))
