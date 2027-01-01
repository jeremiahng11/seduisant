"""Outlet staff, front desk and outlet managers can only use client data, bookings and sales while clocked in
(on a break counts). Off duty they can still clock in, see their own attendance, leave, payslips, commission and
notifications. HQ roles aren't affected. Admins exempt chosen people with the 'duty.always_on' feature (e.g. the
'Always on (no clock-in)' group)."""
from django.core.cache import cache
from django.utils import timezone

from core import conf
from core.models import Role

GATED = {Role.STAFF, Role.FRONT_DESK, Role.OUTLET_MANAGER}
ALLOWED = ("/api/me", "/api/auth/", "/api/attendance", "/api/leave", "/api/time-off", "/api/extra-hours",
           "/api/payroll/payslips", "/api/commission/statements", "/api/notifications", "/api/outlets",
           "/api/staff", "/api/clock-display", "/api/accounts/", "/api/devices", "/api/version", "/api/health")


def _key(uid):
    return f"onduty:{uid}"


def on_duty(user):
    v = cache.get(_key(user.pk))
    if v is None:
        from workforce.models import ClockEvent
        sp = getattr(user, "staff_profile", None)
        last = None
        if sp is not None:
            start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
            last = ClockEvent.objects.filter(staff=sp, at__gte=start, result__in=["ACCEPTED", "CORRECTED"]) \
                .order_by("-at").values_list("kind", flat=True).first()
        v = bool(last and last != "OUT")
        cache.set(_key(user.pk), v, 60)
    return v


def forget(user_id):
    cache.delete(_key(user_id))


def locked(user):
    """True when this person must clock in before using client data, bookings and sales."""
    if user.role not in GATED or not conf.get("DUTY_LOCK"):
        return False
    from core.permissions import caps_for
    if "duty.always_on" in caps_for(user):
        return False
    return not on_duty(user)


def allowed_path(path):
    return path.startswith(ALLOWED)
