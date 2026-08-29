"""Health check.

Verifies the three things Phase 0 promises: Django boots, Postgres and Redis are
reachable, and libvips is importable inside the container (with its version, so a
mismatch is visible rather than a silent runtime ImportError later).
"""
from django.core.cache import cache
from django.db import connection
from rest_framework.decorators import api_view
from rest_framework.response import Response


def _check_database() -> tuple[bool, str]:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True, "ok"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_redis() -> tuple[bool, str]:
    try:
        cache.set("healthcheck", "1", timeout=5)
        return (cache.get("healthcheck") == "1"), "ok"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_libvips() -> tuple[bool, str]:
    try:
        import pyvips

        version = f"{pyvips.version(0)}.{pyvips.version(1)}.{pyvips.version(2)}"
        return True, f"libvips {version}"
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


def _check_openslide() -> tuple[bool, str]:
    try:
        import openslide

        return True, openslide.__library_version__
    except Exception as exc:  # pragma: no cover - failure path
        return False, f"{type(exc).__name__}: {exc}"


@api_view(["GET"])
def health(request):
    checks = {
        "database": _check_database(),
        "redis": _check_redis(),
        "libvips": _check_libvips(),
        "openslide": _check_openslide(),
    }
    healthy = all(ok for ok, _ in checks.values())
    body = {
        "status": "ok" if healthy else "degraded",
        "checks": {name: {"ok": ok, "detail": detail} for name, (ok, detail) in checks.items()},
    }
    return Response(body, status=200 if healthy else 503)
