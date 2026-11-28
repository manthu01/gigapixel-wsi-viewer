"""Anonymous per-visitor identity for the public demo (DEPLOY_DEMO_SPEC.md).

In ``DEMO_MODE`` every annotation a visitor draws is tagged with a random id
from the ``wsi_sid`` cookie, so visitors see the seeded annotations plus their
own and nobody else's. It is not authentication — just a 128-bit unguessable
partition key with no account behind it.

The id is assigned lazily: a view that needs it calls :func:`visitor_sid`, and
only then does the response carry ``Set-Cookie``. Tiles and thumbnails never
ask for it, so their ``Cache-Control: public, immutable`` responses never carry
a cookie that a shared cache could store and hand to someone else.
"""
from __future__ import annotations

import re
import uuid

from django.conf import settings
from django.utils.cache import patch_vary_headers

_SID_RE = re.compile(r"^[0-9a-f]{32}$")


def visitor_sid(request) -> str | None:
    """The visitor's demo id, or ``None`` outside DEMO_MODE.

    Accepts a DRF ``Request`` or a Django ``HttpRequest``. Issues a fresh id
    (and marks the response to set the cookie) when the cookie is missing or
    malformed.
    """
    if not settings.DEMO_MODE:
        return None
    request = getattr(request, "_request", request)  # unwrap DRF Request
    sid = getattr(request, "_wsi_sid", None)
    if sid is None:
        raw = request.COOKIES.get(settings.DEMO_SID_COOKIE, "")
        if _SID_RE.match(raw):
            sid = raw
        else:
            sid = uuid.uuid4().hex
            request._wsi_sid_new = True
        request._wsi_sid = sid
    return sid


class VisitorSessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(request, "_wsi_sid", None) is None:
            return response
        # The response depends on who asked; never let a cache share it.
        patch_vary_headers(response, ["Cookie"])
        if getattr(request, "_wsi_sid_new", False):
            response.set_cookie(
                settings.DEMO_SID_COOKIE,
                request._wsi_sid,
                max_age=settings.DEMO_SID_MAX_AGE,
                httponly=True,
                samesite="Lax",
                secure=request.is_secure(),
            )
        return response
