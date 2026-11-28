"""Rate limits for the annotation write endpoints in the public demo.

Per client IP (DRF ``get_ident``: REMOTE_ADDR, or X-Forwarded-For when
``NUM_PROXIES`` is set). Active only in ``DEMO_MODE`` and only for unsafe
methods, so reads and local development are never throttled. Tiles are not
throttled anywhere: a single zoom legitimately fetches hundreds per second.

The rate is read from settings on every request (not frozen at import like
DRF's ``DEFAULT_THROTTLE_RATES``) so it can be changed with an env var or an
``override_settings`` in tests.
"""
from django.conf import settings
from rest_framework.permissions import SAFE_METHODS
from rest_framework.throttling import SimpleRateThrottle


class _DemoWriteThrottle(SimpleRateThrottle):
    rate_setting: str = ""

    def get_rate(self):
        return getattr(settings, self.rate_setting)

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}

    def allow_request(self, request, view):
        if not settings.DEMO_MODE or request.method in SAFE_METHODS:
            return True
        # Re-read in case settings changed since __init__.
        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)
        return super().allow_request(request, view)


class AnnotationCreateThrottle(_DemoWriteThrottle):
    scope = "annotation_create"
    rate_setting = "ANNOTATION_CREATE_RATE"


class AnnotationEditThrottle(_DemoWriteThrottle):
    scope = "annotation_edit"
    rate_setting = "ANNOTATION_EDIT_RATE"
