"""Configuración de __SA_PROJECT_NAME__. Todo lo que cambia entre entornos sale del entorno (`.env` en local, ver `.env.example`)."""

import os
import sys
import warnings
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

TESTING = sys.argv[1:2] == ["test"] or os.environ.get("TESTING") == "1"


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value.strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError as error:
        raise ImproperlyConfigured(f"{name} tiene que ser un número entero") from error


def env_list(name: str, default: str = "") -> list:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def database_from_url(url: str) -> dict:
    """sqlite:///db.sqlite3 (relativa al proyecto), sqlite:////ruta/absoluta o postgres://usuario:clave@host:5432/nombre."""
    if not url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    parts = urlsplit(url)
    if parts.scheme == "sqlite":
        name = parts.path[1:] if parts.path.startswith("/") else parts.path
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": name if os.path.isabs(name) else BASE_DIR / name}
    if parts.scheme in ("postgres", "postgresql", "pgsql"):
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parts.path.lstrip("/")),
            "USER": unquote(parts.username or ""),
            "PASSWORD": unquote(parts.password or ""),
            "HOST": parts.hostname or "",
            "PORT": str(parts.port or ""),
            "OPTIONS": dict(parse_qsl(parts.query)),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    raise ImproperlyConfigured(f"DATABASE_URL con un esquema que no se entiende: {parts.scheme}")


# --- Base -----------------------------------------------------------------------------------------------------------

SITE_NAME = os.environ.get("SITE_NAME", "__SA_PROJECT_NAME__")
SITE_URL = os.environ.get("SITE_URL", "http://localhost:8000").rstrip("/")
DEBUG = env_bool("DEBUG", False)
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG or TESTING:
        SECRET_KEY = "solo-para-desarrollo-no-usar-en-produccion"
    else:
        raise ImproperlyConfigured("Falta SECRET_KEY en el entorno (.env)")
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "scraper",
    "catalog",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "catalog.context.site",
            ],
        },
    },
]

DATABASES = {"default": database_from_url(os.environ.get("DATABASE_URL", ""))}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
if TESTING or not os.environ.get("REDIS_URL"):
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "/admin/login/"

LANGUAGE_CODE = "es"
TIME_ZONE = os.environ.get("TIME_ZONE", "Europe/Madrid")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
if DEBUG or TESTING:  # Sin `collectstatic` en local no hay staticfiles/ y WhiteNoise avisa en cada arranque; sirve desde static/ igual
    warnings.filterwarnings("ignore", message=r"No directory at: .*staticfiles")  # Lo lanza WhiteNoise a nombre de Django (stacklevel)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    # En producción, con hash y comprimidos (hace falta `collectstatic`, lo hace el Dockerfile). En local y en los tests, tal cual
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if (DEBUG or TESTING)
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

if not DEBUG and not TESTING:
    SESSION_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = env_bool("SECURE_COOKIES", True)
    SECURE_CONTENT_TYPE_NOSNIFF = True
    if env_bool("BEHIND_TLS_PROXY", False):  # Detrás de Caddy/Nginx con HTTPS
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        "scraper": {"level": os.environ.get("LOG_LEVEL", "INFO"), "handlers": ["console"], "propagate": False},
        "catalog": {"level": os.environ.get("LOG_LEVEL", "INFO"), "handlers": ["console"], "propagate": False},
    },
}
if TESTING:  # Los tests provocan fallos a propósito (bloqueos, 503, receptores rotos): que no ensucien la salida
    LOGGING["root"]["level"] = "CRITICAL"
    LOGGING["loggers"] = {name: {"level": "CRITICAL", "handlers": [], "propagate": False} for name in ("scraper", "catalog", "django")}

# --- Cola (Celery) ----------------------------------------------------------------------------------------------------
# Worker y programador: `make worker`. Con CELERY_EAGER=true (local sin Redis) las tareas se hacen en el acto, en el mismo proceso

CELERY_BROKER_URL = REDIS_URL
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = TESTING or env_bool("CELERY_EAGER", False)
CELERY_TASK_EAGER_PROPAGATES = TESTING
CELERY_TASK_IGNORE_RESULT = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2, "socket_timeout": 5}
CELERY_TASK_PUBLISH_RETRY = False  # Sin Redis, encolar falla en el acto: la fila del rastreo sigue en cola y crawl_all la reintenta
CELERY_WORKER_CONCURRENCY = env_int("CELERY_CONCURRENCY", 2)

# --- Rastreo ----------------------------------------------------------------------------------------------------------
# Reglas de todas las fuentes: scraper/sources/base.py. Lo de cada fuente: su clase en scraper/sources/

CRAWL_ENABLED = env_bool("CRAWL_ENABLED", False)  # El programador solo lanza rastreos con esto encendido
SCRAPER_BOT_NAME = os.environ.get("SCRAPER_BOT_NAME", "__SA_BOT_NAME__")
SCRAPER_CONTACT = os.environ.get("SCRAPER_CONTACT", SITE_URL)
SCRAPER_USER_AGENT = os.environ.get("SCRAPER_USER_AGENT") or f"{SCRAPER_BOT_NAME}/1.0 (+{SCRAPER_CONTACT})"
SCRAPER_TIMEOUT_SECONDS = env_int("SCRAPER_TIMEOUT_SECONDS", 30)
SCRAPER_BLOCK_PAUSE_HOURS = env_int("SCRAPER_BLOCK_PAUSE_HOURS", 24)  # Si una fuente dice que no, no se insiste en este tiempo
SCRAPER_RUN_STALE_HOURS = env_int("SCRAPER_RUN_STALE_HOURS", 2)  # Un rastreo «en curso» que lleva esto sin avanzar murió con su worker
SCRAPER_EXCLUDED_SOURCES = env_list("SCRAPER_EXCLUDED_SOURCES")  # Fuentes del código que no se usan en este despliegue
ITEMS_STALE_AFTER_DAYS = env_int("ITEMS_STALE_AFTER_DAYS", 14)  # Lo que ninguna fuente enseña desde hace tanto se da por retirado

# Navegador para las fuentes con kind = "browser" (pip install -r requirements-browser.txt && playwright install chromium).
# BROWSER_CDP_URL: un Chromium propio en otra máquina o contenedor (ws://...); vacío: uno local
BROWSER_CDP_URL = os.environ.get("BROWSER_CDP_URL", "")
BROWSER_HEADLESS = env_bool("BROWSER_HEADLESS", True)

# Claves de las fuentes que las necesitan (required_settings de cada fuente). Añade aquí las tuyas:
# EJEMPLO_API_KEY = os.environ.get("EJEMPLO_API_KEY", "")
