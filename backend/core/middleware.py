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


# ---------------------------------------------------------------------------
# Full audit trail: every change made by every user, plus sign-ins and views of sensitive data
# ---------------------------------------------------------------------------
import json  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SENSITIVE_READS = ("/api/payroll/", "/api/commission/statements", "/api/hr/", "/api/pins/", "/api/audit",
                   "/api/payroll", "/admin/compensation/", "/api/payslips", "/api/salaries", "/api/me/payslips",
                   "/api/access/", "/api/users", "/api/einvoice", "/api/legacy-bookings", "/api/imports",
                   "/api/transactions", "/api/reports")
CLIENT_RECORD = re.compile(r"^/api/(clients|staff)/\d+")   # opening one person's record (not list searches)
DOWNLOAD = re.compile(r"/(pdf|csv|export|template)/?$")     # any file download
SKIP = ("/api/health", "/api/auth/refresh", "/api/notifications/")   # marking alerts as read is not an action
REDACT = re.compile(r"pass|otp|^code$|pin$|^pin|token|access|refresh|secret|key|card|cvv|account_no", re.I)
_NUM = re.compile(r"^\d+$")


def _clean(v, depth=0):
    if depth > 4:
        return "…"
    if isinstance(v, dict):
        return {k: ("[hidden]" if REDACT.search(str(k)) else _clean(x, depth + 1)) for k, x in list(v.items())[:40]}
    if isinstance(v, list):
        return [_clean(x, depth + 1) for x in v[:20]]
    if isinstance(v, str) and len(v) > 200:
        return v[:200] + "…"
    return v


def _area(path):
    """/api/payroll/salaries/12/compute -> ('payroll/salaries/compute', '12')"""
    parts = [p for p in path.split("/") if p][1:]
    ident = next((p for p in parts if _NUM.match(p)), "")
    return "/".join(p for p in parts if not _NUM.match(p))[:60], ident


class AuditTrailMiddleware:
    """Logs every write (successful or refused), every sign-in attempt and every view of pay, HR, PIN,
    client or audit data, for all users including Django admin. Specific business events are also logged
    with before/after values by the services themselves."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if not (path.startswith("/api/") or path.startswith("/admin/")):
            return self.get_response(request)
        started = time.monotonic()
        if path.startswith(SKIP):
            response = self.get_response(request)
            _api_log(request, response, started)
            return response
        write = request.method in WRITE_METHODS
        sensitive = request.method == "GET" and (path.startswith(SENSITIVE_READS) or bool(CLIENT_RECORD.match(path))
                                                 or bool(DOWNLOAD.search(path)) or "export" in request.GET)
        body = None
        if write and request.content_type == "application/json":
            try:
                body = _clean(json.loads(request.body or b"{}"))
            except (ValueError, UnicodeDecodeError):
                body = "[unreadable]"
        elif write and request.content_type and request.content_type.startswith("multipart"):
            body = "[form upload]"
        response = self.get_response(request)
        _api_log(request, response, started)
        if not (write or sensitive):
            return response
        try:
            self._log(request, response, body, write)
        except Exception:  # the audit must never break the user's request
            import logging
            logging.getLogger("audit").exception("audit middleware failed")
        return response

    def _log(self, request, response, body, write):
        from core import audit
        from core.models import User

        path, status = request.path, response.status_code
        user = getattr(request, "user", None)
        actor = user if user is not None and user.is_authenticated else None
        if path.startswith("/api/auth/"):
            phone = body.get("phone") if isinstance(body, dict) else None
            if actor is None and phone:
                actor = User.objects.filter(phone=phone).first()
            kind = ("otp" if path.endswith("otp/request") else "register" if path.endswith("member/register")
                    else "password_change" if path.endswith("auth/password") else "mfa_setup" if "mfa" in path else "login")
            action = f"auth.{kind}." + ("ok" if status < 400 else "failed")
            audit.log(action, actor=actor, outlet=getattr(actor, "outlet_id", None), entity="auth",
                      after={"phone": phone, "status": status})
            return
        if path.startswith("/admin/"):
            entity, ident = ("admin/" + "/".join(p for p in path.split("/")[2:5] if p and not _NUM.match(p)))[:60], \
                next((p for p in path.split("/") if _NUM.match(p)), "")
        else:
            entity, ident = _area(path)
        verb = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete", "GET": "view"}[request.method]
        outcome = "" if status < 400 else (".denied" if status in (401, 403) else ".failed")
        after = {"path": path, "status": status}
        if request.GET:
            after["query"] = _clean(request.GET.dict())
        if body is not None:
            after["data"] = body
        audit.log(f"request.{verb}{outcome}", actor=actor, outlet=getattr(actor, "outlet_id", None),
                  entity=entity, entity_id=ident, after=after)


def _api_log(request, response, started):
    """One row per API / admin call — every method, every user, signed in or not, whatever the outcome."""
    try:
        from core.models import ApiRequestLog
        if request.path == "/api/health":
            return
        user = getattr(request, "user", None)
        u = user if user is not None and user.is_authenticated else None
        q = _clean(request.GET.dict()) if request.GET else None
        ApiRequestLog.objects.create(
            user=u, role=getattr(u, "role", "") or "", outlet_id=getattr(u, "outlet_id", None),
            method=request.method[:8], path=request.path[:300], query=q, status=getattr(response, "status_code", 0),
            ms=int((time.monotonic() - started) * 1000), ip=client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:200])
    except Exception:  # the log must never break the user's request
        import logging
        logging.getLogger("audit").exception("api request log failed")


def log_job(name, status, ms, detail=None):
    """Background jobs (reminders, releasing unpaid bookings, PIN rotation, e-Invoice checks…) go in the same log."""
    try:
        from core.models import ApiRequestLog
        ApiRequestLog.objects.create(method="JOB", path=name[:300], status=status, ms=ms,
                                     query=_clean(detail) if detail else None, role="system")
    except Exception:
        import logging
        logging.getLogger("audit").exception("job log failed")
