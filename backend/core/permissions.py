"""Capability-based access control.

Each role gets a default set of capabilities. The Owner can add or remove capabilities per user
(User.extra_caps / revoked_caps). Salary and payroll capabilities belong to the Owner only by default:
Accounts and HR Admin do NOT get them.
"""
from rest_framework.permissions import BasePermission

from core.models import Role

CAPS = {
    # organisation
    "outlets.manage": "Create and edit outlets, hours, rooms",
    "settings.manage": "System settings such as currency",
    "users.manage": "Add internal users and set their roles",
    "catalog.manage": "Edit services, packages, products and price ranges",
    "pricing.approve": "Approve selling prices below the minimum",
    "promo.manage": "Create and authorise promotional campaigns",
    # bookings & sales
    "bookings.all": "See and manage bookings at all outlets",
    "bookings.outlet": "See and manage bookings at own outlet",
    "bookings.own": "See own appointments",
    "sales.pos": "Ring up sales at own outlet",
    "refund.direct": "Refund without a PIN",
    "refund.with_pin": "Refund with today's outlet PIN",
    "confirmations.review": "Resolve disputed / unconfirmed treatments",
    # PIN
    "pins.hold": "View, rotate and send daily PINs",
    "pins.request": "Request today's PIN from HQ",
    # reports
    "reports.group": "Group sales reports",
    "reports.outlet": "Own outlet sales & stock reports (no pay data)",
    "audit.all": "Full audit trail",
    "audit.outlet": "Own outlet audit trail",
    # people
    "staff.manage": "Staff records, transfers, roster",
    "staff.outlet": "Own outlet roster & stand-ins",
    "hr.manage": "Leave types, entitlements, extra-hours conversion settings",
    "hr.approve_all": "Approve leave / extra hours at any outlet",
    "hr.approve_outlet": "Approve leave / extra hours at own outlet",
    "attendance.all": "Attendance for all outlets",
    "attendance.outlet": "Attendance for own outlet",
    # compensation (confidential)
    "commission.rules": "Set commission & service point rules and targets",
    "payroll.view": "View salaries, payroll, commission payouts and payslips",
    "payroll.manage": "Change salaries, run payroll, approve commission payouts",
}

ROLE_CAPS = {
    Role.OWNER: set(CAPS),
    Role.HQ_ADMIN: {
        "outlets.manage", "settings.manage", "users.manage", "catalog.manage", "pricing.approve", "promo.manage",
        "bookings.all", "sales.pos", "refund.direct", "confirmations.review", "pins.hold",
        "reports.group", "audit.all", "staff.manage", "hr.approve_all", "attendance.all", "commission.rules",
    },
    Role.HR_ADMIN: {"hr.manage", "hr.approve_all", "attendance.all", "staff.manage", "confirmations.review"},
    Role.OUTLET_MANAGER: {
        "bookings.outlet", "sales.pos", "refund.with_pin", "confirmations.review", "pins.request",
        "reports.outlet", "audit.outlet", "staff.outlet", "hr.approve_outlet", "attendance.outlet",
    },
    Role.FRONT_DESK: {"bookings.outlet", "sales.pos", "refund.with_pin"},
    Role.STAFF: {"bookings.own"},
    # Accounts: sales reports only — no salary, payroll or commission payout data.
    Role.ACCOUNTS: {"reports.group"},
    Role.CLIENT: set(),
}

# Capabilities that can never be granted to Accounts, whatever extra_caps says.
ACCOUNTS_FORBIDDEN = {"payroll.view", "payroll.manage"}


def caps_for(user):
    if not user or not user.is_authenticated or not user.is_active:
        return frozenset()
    caps = set(ROLE_CAPS.get(user.role, set()))
    caps |= set(user.extra_caps or [])
    caps -= set(user.revoked_caps or [])
    if user.role == Role.ACCOUNTS:
        caps -= ACCOUNTS_FORBIDDEN
    if getattr(user, "staff_profile", None) is not None and user.role != Role.CLIENT:
        if user.staff_profile.is_beautician:
            caps.add("bookings.own")
    return frozenset(caps & set(CAPS))


def has_any(user, *caps):
    c = caps_for(user)
    return any(x in c for x in caps)


class HasCap(BasePermission):
    """Usage: permission_classes = [HasCap.of("payroll.view")] — any of the listed caps passes."""

    caps = ()

    @classmethod
    def of(cls, *caps):
        return type("HasCap_" + "_".join(c.replace(".", "_") for c in caps), (cls,), {"caps": caps})

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and has_any(request.user, *self.caps))


class IsInternal(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role != Role.CLIENT)


class IsClient(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == Role.CLIENT)


def outlet_scope(user, all_cap, outlet_cap):
    """Return None for 'all outlets', an outlet id for single-outlet scope, or raise if neither."""
    from django.core.exceptions import PermissionDenied
    if has_any(user, all_cap):
        return None
    if has_any(user, outlet_cap) and user.outlet_id:
        return user.outlet_id
    raise PermissionDenied("No access to this data")
