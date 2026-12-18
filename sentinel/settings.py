"""Each service runs in its own OS process with its own database and secret."""

import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from . import regions

ROLE = os.getenv("ABM_ROLE", "console")
if ROLE not in ("console", "shop", "office"):
    raise ImproperlyConfigured("ABM_ROLE")
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def flag(variable):
    value = os.getenv(variable, "0")
    if value not in ("0", "1"):
        raise ImproperlyConfigured(variable + " должен быть 0 или 1")
    return value == "1"


PUBLIC = flag("ABM_PUBLIC")
REGIONS = regions.load(ROLE, os.getenv("ABM_REGIONS_FILE", ""), os.getenv("ABM_REGIONS_SHA256", ""))
PILOT_OPEN = flag("ABM_PILOT_OPEN")
CONTACT = os.getenv("ABM_CONTACT", "").strip()
try:
    PILOT_END = int(os.getenv("ABM_PILOT_END", "0"))
except ValueError as exc:
    raise ImproperlyConfigured("ABM_PILOT_END задаётся в секундах Unix") from exc
if PILOT_OPEN and (
    not 4 <= len(CONTACT) <= 200 or not CONTACT.isprintable() or not 1 <= PILOT_END <= 253402300799
):
    raise ImproperlyConfigured("До открытия укажите публичный контакт и дату окончания пилота")

HOME = Path(
    os.environ.get("ABM_HOME", Path.home() / ".local" / "share" / "auth-behavior-monitor")
).resolve()
if "pytest" in sys.modules and "ABM_HOME" not in os.environ:
    import tempfile

    HOME = Path(tempfile.mkdtemp(prefix="abm-tests-"))
HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
BASE_PORT = int(os.getenv("ABM_PORT", "8740"))
ROLES = ("console", "shop", "office")
ORIGINS = {}
for i, name in enumerate(ROLES):
    origin = os.getenv(
        f"ABM_{name.upper()}_URL", "" if PUBLIC else f"http://127.0.0.1:{BASE_PORT + i}"
    )
    u = urlsplit(origin)
    if (
        not u.hostname
        or u.username
        or u.password
        or u.path
        or u.query
        or u.fragment
        or (PUBLIC and u.scheme != "https")
        or (not PUBLIC and (u.hostname != "127.0.0.1" or u.scheme != "http"))
    ):
        raise ImproperlyConfigured("Нужны адреса трёх служб без завершающего слеша")
    ORIGINS[name] = origin
if len(set(ORIGINS.values())) != 3:
    raise ImproperlyConfigured("Укажите отдельные адреса служб")


def key(label):
    if PUBLIC:
        val = os.environ.get("ABM_" + label.upper(), "")
        if len(val) < 48:
            raise ImproperlyConfigured("Настройте уникальный секрет ABM_" + label.upper())
        return val
    path = HOME / (label + ".secret")
    try:
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="ascii"
        ) as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(20):
        val = path.read_text("ascii")
        if len(val) >= 48:
            return val
        time.sleep(0.025)
    raise ImproperlyConfigured("Проверьте секрет " + label)


SECRET_KEY = key(ROLE + "_secret")
SITE_KEYS = {s: key(s + "_key") for s in ("shop", "office") if ROLE in ("console", s)}
PREVIOUS_KEYS = {}
for site in SITE_KEYS:
    label = f"ABM_{site.upper()}_PREVIOUS_KEY"
    previous = os.getenv(label, "")
    if previous:
        if ROLE != "console" or not PUBLIC or len(previous) < 48:
            raise ImproperlyConfigured("Проверьте прежний ключ " + label)
        PREVIOUS_KEYS[site] = previous
del previous
keys = [SECRET_KEY, *SITE_KEYS.values(), *PREVIOUS_KEYS.values()]
if len(set(keys)) != len(keys):
    raise ImproperlyConfigured("Ключи должны быть различны")
DEBUG = False
ALLOWED_HOSTS = [urlsplit(ORIGINS[ROLE]).hostname]
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "sentinel",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "sentinel.middleware.Boundary",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
ROOT_URLCONF = "sentinel.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "ru"
USE_I18N = False
DATA_UPLOAD_MAX_MEMORY_SIZE = 65536
if PUBLIC:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ["PGDATABASE"],
            "USER": os.environ["PGUSER"],
            "PASSWORD": os.environ["PGPASSWORD"],
            "HOST": os.environ["PGHOST"],
            "PORT": os.environ.get("PGPORT", "5432"),
            "OPTIONS": {"sslmode": os.environ.get("PGSSLMODE", "require")},
        }
    }
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 86400
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": HOME / (ROLE + ".sqlite3"),
            "OPTIONS": {"timeout": 12, "transaction_mode": "IMMEDIATE"},
        }
    }
SESSION_COOKIE_NAME = ("__Host-" if PUBLIC else "") + "abm_" + ROLE
# Cookies are scoped to a host, not to its port. Don't mix the demo with a saved session.
if not PUBLIC and BASE_PORT != 8740:
    SESSION_COOKIE_NAME += "_" + str(BASE_PORT)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = PUBLIC
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_AGE = 8 * 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_NAME = SESSION_COOKIE_NAME + "_csrf"
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SECURE = PUBLIC
CSRF_COOKIE_HTTPONLY = True
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 15},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
CSRF_FAILURE_VIEW = "sentinel.middleware.csrf_failed"
VERSION = "0.6.1"
