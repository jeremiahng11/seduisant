"""Clock-in display: a public page (/clock-display) for the tablet at each outlet's front desk. No staff account is
signed in on it: it is unlocked with a password that HQ sets in Settings, then the outlet is chosen and the rotating
clock-in QR is shown. Each tablet stays unlocked until HQ changes or removes the password."""
from django.contrib.auth.hashers import check_password, make_password
from django.core import signing
from django.core.cache import cache
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from core import audit, conf
from core.errors import BusinessError
from core.permissions import HasCap

SALT = "clock-display"
MAX_AGE = 400 * 24 * 3600
RENEW_AFTER = 7 * 24 * 3600         # while the display is running, its unlock renews itself weekly: it never runs out


class UnlockThrottle(ScopedRateThrottle):
    scope = "otp"


def _setting(key, value):
    from core.models import SystemSetting
    SystemSetting.objects.update_or_create(key=key, defaults={"value": value})
    cache.delete(f"setting:{key}")


def _version():
    try:
        return int(conf.get("CLOCK_DISPLAY_VERSION") or 1)
    except (TypeError, ValueError):
        return 1


def _outlets():
    from core.models import Outlet
    return [{"id": o.pk, "name": o.name} for o in Outlet.objects.filter(is_active=True).order_by("name")]


def _new_token():
    import time
    return signing.dumps({"v": _version(), "t": int(time.time())}, salt=SALT)


def _check(request):
    raw = request.headers.get("X-Clock-Display") or ""
    try:
        data = signing.loads(raw, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature:
        raise BusinessError("display_locked", "Enter the display password", 401)
    if data.get("v") != _version():
        raise BusinessError("display_locked", "This display was logged out from Settings. Enter the password.", 401)
    if not conf.get("CLOCK_DISPLAY_PASSWORD"):
        # switched off for now: the tablet waits (stays logged in) and carries on when it's switched back on
        raise BusinessError("display_off", "The clock-in display is switched off in Settings.", 503)
    return data


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([UnlockThrottle])
def unlock(request):
    """{password} -> {token, outlets}. The token keeps this tablet unlocked."""
    stored = conf.get("CLOCK_DISPLAY_PASSWORD") or ""
    if not stored:
        raise BusinessError("display_off", "The clock-in display isn't set up yet. HQ sets its password in Settings.")
    if not check_password(str(request.data.get("password") or ""), stored):
        audit.log("clock_display.wrong_password", actor=None, entity="ClockDisplay", entity_id="",
                  after={"ip": request.META.get("REMOTE_ADDR", "")})
        raise BusinessError("wrong_password", "Wrong password")
    audit.log("clock_display.unlock", actor=None, entity="ClockDisplay", entity_id="",
              after={"ip": request.META.get("REMOTE_ADDR", "")})
    return Response({"token": _new_token(), "outlets": _outlets()})


@api_view(["GET"])
@permission_classes([AllowAny])
def outlets(request):
    _check(request)
    return Response(_outlets())


@api_view(["GET"])
@permission_classes([AllowAny])
def qr(request):
    """?outlet=ID -> the live clock-in code for that outlet (same as the signed-in kiosk page)."""
    from core.models import Outlet
    from workforce import services
    import time
    data = _check(request)
    renew = _new_token() if time.time() - int(data.get("t") or 0) > RENEW_AFTER else None
    outlet = Outlet.objects.filter(pk=request.query_params.get("outlet") or 0, is_active=True).first()
    if outlet is None:
        raise BusinessError("outlet_required", "Choose which outlet this display is at")
    win = int(conf.get("KIOSK_QR_WINDOW_SECONDS"))
    now = timezone.now().timestamp()
    return Response({"outlet": outlet.pk, "outlet_name": outlet.name, "token": services.kiosk_token(outlet.pk),
                     "refresh_in": int(win - now % win), "server_time": timezone.now(),
                     **({"display_token": renew} if renew else {})})


@api_view(["GET", "PUT"])
@permission_classes([HasCap.of("settings.manage")])
def settings_view(request):
    """GET -> {enabled}. PUT {password}: set or change the password ("" switches the display off for now).
    Tablets already unlocked stay logged in: a display only logs out when someone logs it out, on the tablet or with
    PUT {logout_all: true} here (e.g. if its address got out)."""
    if request.method == "PUT":
        if request.data.get("logout_all"):
            _setting("CLOCK_DISPLAY_VERSION", _version() + 1)
            audit.log("settings.clock_display_logout_all", actor=request.user, entity="Setting", entity_id="clock_display")
            return Response({"enabled": bool(conf.get("CLOCK_DISPLAY_PASSWORD")), "logged_out": True})
        pw = str(request.data.get("password") or "")
        if pw and len(pw) < 6:
            raise BusinessError("weak_password", "Use at least 6 characters")
        _setting("CLOCK_DISPLAY_PASSWORD", make_password(pw) if pw else "")
        audit.log("settings.clock_display", actor=request.user, entity="Setting", entity_id="clock_display",
                  after={"enabled": bool(pw)})          # never the password
    return Response({"enabled": bool(conf.get("CLOCK_DISPLAY_PASSWORD"))})
