"""
Django settings for the WSI viewer.

Phase 0: scaffolding only. Just enough to boot, connect to Postgres and Redis,
and answer a health check.
"""
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
)

_DEV_SECRET = "dev-insecure-change-me"
SECRET_KEY = env("DJANGO_SECRET_KEY", default=_DEV_SECRET)
DEBUG = env("DJANGO_DEBUG")
if not DEBUG and SECRET_KEY == _DEV_SECRET:
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be set when DJANGO_DEBUG=0 — generate one with "
        "python -c \"import secrets; print(secrets.token_urlsafe(50))\""
    )
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])

# Production sits behind Caddy (TLS) -> nginx -> gunicorn, so the request
# Django sees is plain HTTP. Trust Caddy's X-Forwarded-Proto so is_secure()
# is right (the demo cookie gets the Secure flag). Only safe because nothing
# but the proxy chain can reach Django; off by default for local dev.
if env.bool("DJANGO_BEHIND_TLS_PROXY", default=False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "daphne",
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "core",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "core.middleware.VisitorSessionMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", default="wsi"),
        "USER": env("POSTGRES_USER", default="wsi"),
        "PASSWORD": env("POSTGRES_PASSWORD", default="wsi"),
        "HOST": env("POSTGRES_HOST", default="postgres"),
        "PORT": env("POSTGRES_PORT", default="5432"),
    }
}

REDIS_URL = env("REDIS_URL", default="redis://redis:6379/0")

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL]},
    }
}

# --- Celery ---
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TRACK_STARTED = True

# --- Tile serving (SPEC.md 5.3) ---
# "naive" | "cached" | "xaccel". Default is the endpoint of the progression;
# "xaccel" needs nginx in front (it is, for the app). The Phase 6 benchmark
# overrides this per request with ?impl=.
TILE_SERVING = env("TILE_SERVING", default="xaccel")
TILE_META_CACHE_TTL = env.int("TILE_META_CACHE_TTL", default=300)

# --- Storage ---
STORAGE_BACKEND = env("STORAGE_BACKEND", default="filesystem")
TILE_ROOT = Path(env("TILE_ROOT", default="/data/slides"))
UPLOAD_ROOT = Path(env("UPLOAD_ROOT", default="/data/uploads"))

# Slide uploads are large. Django streams file parts to a temp file above
# FILE_UPLOAD_MAX_MEMORY_SIZE; the non-file part of the request stays tiny.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# --- DRF ---
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    # How many reverse proxies append to X-Forwarded-For in front of Django.
    # Throttling keys on the client IP, so behind Caddy -> nginx this must be 2
    # or every visitor shares nginx's address. None = trust REMOTE_ADDR only.
    "NUM_PROXIES": env.int("DRF_NUM_PROXIES", default=None),
    # The browsable API needs Django's static files, which production doesn't
    # serve; JSON only there.
    "DEFAULT_RENDERER_CLASSES": (
        ["rest_framework.renderers.JSONRenderer"]
        + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else [])
    ),
}

# --- Public demo (DEPLOY_DEMO_SPEC.md Phase 1) ---
# Off by default: local runs keep uploads, deletes and shared annotations.
# On: uploads/slide deletes/retries are refused, annotations are scoped to an
# anonymous per-visitor cookie, capped, and the write endpoints are throttled.
DEMO_MODE = env.bool("DEMO_MODE", default=False)
DEMO_SOURCE_URL = env(
    "DEMO_SOURCE_URL", default="https://github.com/manthu01/gigapixel-wsi-viewer"
)
DEMO_SID_COOKIE = "wsi_sid"
DEMO_SID_MAX_AGE = 30 * 24 * 3600
DEMO_ANNOTATION_CAP = env.int("DEMO_ANNOTATION_CAP", default=50)
DEMO_ANNOTATION_TTL_HOURS = env.int("DEMO_ANNOTATION_TTL_HOURS", default=24)
# Per client IP, demo mode only. Creates are the abuse vector; edits get more
# headroom because dragging a vertex or recolouring a shape is one PATCH each.
# Tiles are deliberately NOT throttled — one zoom gesture fetches hundreds.
ANNOTATION_CREATE_RATE = env("ANNOTATION_CREATE_RATE", default="30/min")
ANNOTATION_EDIT_RATE = env("ANNOTATION_EDIT_RATE", default="120/min")

CORS_ALLOW_ALL_ORIGINS = DEBUG

AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
