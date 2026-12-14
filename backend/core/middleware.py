import threading

_local = threading.local()


def current_request():
    return getattr(_local, "request", None)


class RequestContextMiddleware:
    """Keeps the current request available to the audit logger (client IP and device id)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.request = request
        try:
            return self.get_response(request)
        finally:
            _local.request = None


def client_ip(request):
    if request is None:
        return None
    fwd = request.META.get("HTTP_X_FORWARDED_FOR")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


class HealthCheckMiddleware:
    """Answers Render's health probe before host validation and the HTTPS redirect.

    Render probes over its private network with an internal Host header and plain HTTP,
    which ALLOWED_HOSTS and SECURE_SSL_REDIRECT would otherwise reject.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/api/health":
            from django.db import connection
            from django.http import JsonResponse

            try:
                with connection.cursor() as c:
                    c.execute("SELECT 1")
            except Exception:
                return JsonResponse({"ok": False}, status=503)
            return JsonResponse({"ok": True})
        return self.get_response(request)
