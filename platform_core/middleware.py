import logging
import time
import uuid

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect

from .observability import request_id_context
from .services import begin_feature_cache, end_feature_cache

logger = logging.getLogger("digitalbrain.requests")


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = str(uuid.uuid4())
        request.request_id = request_id
        token = request_id_context.set(request_id)
        features = begin_feature_cache()
        started = time.perf_counter()
        try:
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = -1
            if length < 0:
                response = HttpResponse("Invalid content length.", status=400)
            elif length > settings.DATA_UPLOAD_MAX_MEMORY_SIZE:
                response = HttpResponse("Request is too large.", status=413)
            else:
                response = self.get_response(request)
            response["X-Request-ID"] = request_id
            response["Content-Security-Policy"] = (
                "default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; "
                "connect-src 'self'; form-action 'self'; base-uri 'none'; "
                "frame-ancestors 'none'"
            )
            response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
            logger.info(
                "request",
                extra={
                    "event": "http.request",
                    "request_id": request_id,
                    "route": getattr(getattr(request, "resolver_match", None), "url_name", None),
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            return response
        finally:
            end_feature_cache(features)
            request_id_context.reset(token)


class PopupMessagesMiddleware:
    """A popup's "Saved" is shown on the page it leads to, not used up on the way.

    `modal.js` posts a form, follows the redirect to learn where it went, then opens
    that address. The page it read on the way had already shown the message to nobody.
    Its `X-Modal-Form` header names the form's own address and follows the redirect,
    so a GET of any other page is that reading, and its messages are left for the
    next. Nothing is kept for a page the popup itself draws.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        form = request.headers.get("X-Modal-Form")
        if form and request.method == "GET" and request.path != form:
            stored = getattr(request, "_messages", None)
            if stored is not None and stored.used:
                stored.used = False
        return response


class ResponsePolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.user.is_authenticated
            and request.user.must_change_password
            and request.path
            not in {"/accounts/password/", "/accounts/logout/", "/branding/logo.png"}
            and not request.path.startswith("/static/")
        ):
            response = redirect("password")
        else:
            response = self.get_response(request)
        # Bearer-token API answers carry the same private graph evidence a signed-in
        # page does, but they never populate request.user, so the session test alone
        # left them with no cache directive at all.
        if (
            request.user.is_authenticated
            or request.path.startswith("/accounts/")
            or request.path.startswith("/api/")
        ):
            response["Cache-Control"] = "no-store"
        return response
