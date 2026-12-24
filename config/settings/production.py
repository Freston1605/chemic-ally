"""
Production settings for ChemicAlly.

Overrides and extends base settings for the production environment.
Required values and optional deployment knobs are supplied through
environment variables so the same image can run on any container host.
"""

import os
import re

from typing import cast

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from config.settings.base import *  # noqa: F403
from config.settings.base import ALLOWED_HOSTS as BASE_ALLOWED_HOSTS
from config.settings.base import LOGGING as BASE_LOGGING
from config.settings.base import REST_FRAMEWORK as BASE_REST_FRAMEWORK


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _required_env(key: str) -> str:
    """Return the value of *key* or raise a descriptive error."""
    value = os.environ.get(key)
    if value is None or not value.strip():
        raise ImproperlyConfigured(
            f"Production setting requires environment variable '{key}' to be set."
        )
    return value


def _env_bool(key: str, default: bool = False) -> bool:
    """Parse a boolean environment setting, failing fast on malformed values."""
    raw = os.environ.get(key)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(
        f"Production setting {key} must be a boolean value "
        f"(true/false); got {raw!r}."
    )


def _env_list(key: str, default: str, *, comma_separated: bool = False):
    """Parse a whitespace-separated environment setting into a list."""
    raw = os.environ.get(key, default)
    if comma_separated:
        raw = raw.replace(",", " ")
    return [part.strip() for part in raw.split() if part.strip()]


# ---------------------------------------------------------------------------
# Core Django settings
# ---------------------------------------------------------------------------

DEBUG = _env_bool("DEBUG", False)

SECRET_KEY = _required_env("SECRET_KEY")

# Build a new list instead of mutating the list imported from base.py.
ALLOWED_HOSTS = [
    *BASE_ALLOWED_HOSTS,
    *_env_list("ALLOWED_HOSTS", ".chemic-ally.xyz"),
]
CSRF_TRUSTED_ORIGINS = _env_list(
    "CSRF_TRUSTED_ORIGINS",
    "https://chemic-ally.xyz https://www.chemic-ally.xyz",
    comma_separated=True,
)


# ---------------------------------------------------------------------------
# HTTPS / SSL Security
# ---------------------------------------------------------------------------

SECURE_SSL_REDIRECT = True

# Reverse proxies / hosting platforms pass the original scheme in this header.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# Signed-cookie sessions keep calculator requests free of any session-table
# round trip. CSRF continues to use its own cookie (the default);
# CSRF_USE_SESSIONS is deliberately left off.
SESSION_ENGINE = 'django.contrib.sessions.backends.signed_cookies'

SECURE_HSTS_SECONDS = 31536000  # 1 year — start with a smaller value when testing
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"


# ---------------------------------------------------------------------------
# Database  (PostgreSQL via generic DATABASE_URL)
# ---------------------------------------------------------------------------

_database_url = _required_env("DATABASE_URL")
_database_config = dj_database_url.parse(_database_url, conn_max_age=0)
if _database_config.get("ENGINE") != "django.db.backends.postgresql":
    raise ImproperlyConfigured(
        "Production setting DATABASE_URL must be a PostgreSQL connection URL "
        "(postgres:// or postgresql://)."
    )
DATABASES = {"default": _database_config}


# ---------------------------------------------------------------------------
# Static files  (WhiteNoise compressed manifest storage)
# ---------------------------------------------------------------------------

STATIC_ROOT = BASE_DIR / "staticfiles"  # noqa: F405

MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
MIDDLEWARE.insert(
    MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
    "whitenoise.middleware.WhiteNoiseMiddleware",
)

# Overriding STORAGES replaces Django's full mapping rather than merging it,
# so keep the "default" FileSystemStorage alias that default_storage and any
# FileField depend on.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}


# ---------------------------------------------------------------------------
# Cache  (M006/S02 -- DRF scoped throttle backstop)
# ---------------------------------------------------------------------------
# Throttle state must be shared by every worker, so production keeps Django's
# DatabaseCache on the configured default database inherited from base.py.
# Django's default LocMemCache is per-process: with N workers the effective
# limit would be N times the configured rate and a burst would never be
# throttled.
#
# The cache table is created by ``createcachetable`` during container startup
# (entrypoint.sh runs it right after ``migrate``); a fresh environment must
# never serve traffic with the throttle's table missing.


# ---------------------------------------------------------------------------
# Throttle rates  (M006/S02 -- R027/R028)
# ---------------------------------------------------------------------------
# The rates are the operational knob of the in-app backstop, so the deployed
# environment can tune them without a code change while base.py keeps the
# reviewable defaults. A malformed value fails the boot here instead of
# reaching DRF, where an unparsable rate raises at request time.
_RATE_PATTERN = re.compile(r"[0-9]+/[0-9]*[smhd][a-z]*")


def _throttle_rate(env_var, default):
    """Return the configured rate for *env_var*, or *default* when unset."""
    value = os.environ.get(env_var, default).strip()
    if not _RATE_PATTERN.fullmatch(value):
        raise ImproperlyConfigured(
            f"Production setting {env_var} must look like '<requests>/<period>' "
            f"(for example '30/min'); got {value!r}."
        )
    return value


_BASE_RATES = cast(
    dict[str, str], BASE_REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
)

REST_FRAMEWORK = {
    **BASE_REST_FRAMEWORK,
    'DEFAULT_THROTTLE_RATES': {
        **_BASE_RATES,
        'simulate': _throttle_rate(
            'THROTTLE_RATE_SIMULATE', _BASE_RATES['simulate']
        ),
        'scores': _throttle_rate(
            'THROTTLE_RATE_SCORES', _BASE_RATES['scores']
        ),
    },
}


# ---------------------------------------------------------------------------
# Logging  (production-tuned)
# ---------------------------------------------------------------------------

LOGGING = {
    **BASE_LOGGING,
    "loggers": {
        "django.request": {
            "level": "WARNING",
        },
        "django.security": {
            "level": "WARNING",
        },
    },
}
