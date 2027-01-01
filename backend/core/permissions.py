"""Capability-based access control.

A person's features = their role's defaults (as adjusted by HQ in Access control) + the features of every user
group they belong to + features given to them personally − features removed from them personally.
Salary and payroll features belong to the Owner only by default, and only the Owner can hand them out —
usually through the preset "Payroll" group, so only chosen Finance people see salaries.
"""
import time

from rest_framework.permissions import BasePermission

from core.models import Role

CAPS = {
    # organisation
    "outlets.manage": "Create and edit outlets, hours, rooms",
    "outlet.settings": "Edit own outlet's contact details and opening hours",
    "settings.manage": "System settings such as currency",
    "users.manage": "Add internal users and set their roles",
    "duty.always_on": "Use the app without clocking in (outlet staff and managers are otherwise locked out of client "
                      "data, bookings and sales when not clocked in)",
    "catalog.manage": "Edit services, packages, products and price ranges",
    "payments.setup": "Payment Types page: switch payment types on and off, add payment types and banks",
    "pricing.approve": "Approve selling prices below the minimum",
    "promo.manage": "Create and authorise promotional campaigns",
    # bookings & sales
    "bookings.all": "See and manage bookings at all outlets",
    "bookings.outlet": "See and manage bookings at own outlet",
    "bookings.own": "See own appointments",
    "invoices.create": "Create invoices for clients, download the PDF and send it to the client's app",
    "sales.pos": "Take payments (any switched-on payment type, card details, split payments), ring up sales, record payments towards old-system balances and set a package's total price, at own outlet",
    "refund.direct": "Refund without a PIN",
    "refund.with_pin": "Refund with today's outlet PIN",
    "confirmations.review": "Resolve disputed / unconfirmed treatments",
    "payments.edit_method": "Correct the payment method of a completed payment (reason required; amount, invoice and "
                            "commission stay the same). Outlet managers: their outlet",
    "clients.adjust_balance": "Manually add or adjust a client's treatment / package sessions, balance value, credit "
                              "voucher and wallet (no invoice; doesn't affect sales or commission). HQ / admin by default",
    "clients.assign": "Assign a consultant to clients and link old-system consultant names to staff (outlet managers: their own outlet)",
    "einvoice.issue": "Send an LHDN e-Invoice for a paid sale when the client asks for one",
    "einvoice.manage": "LHDN e-Invoice: company details, weekly / monthly consolidated e-Invoice, cancelling",
    # PIN
    "pins.hold": "View, rotate and send daily PINs",
    "pins.request": "Request today's PIN from HQ",
    # reports
    "reports.group": "Group sales reports",
    "reports.outlet": "Own outlet sales & stock reports (no pay data)",
    "stock.manage": "Record stock in / out, transfers, adjustments and treatment use (managers: own outlet)",
    "audit.all": "Full audit trail",
    "audit.outlet": "Own outlet audit trail",
    # people
    "staff.manage": "Staff records, transfers, roster",
    "staff.outlet": "Own outlet roster & stand-ins",
    "roster.view": "See the duty roster and who is on leave / MC at own outlet",
    "hr.manage": "Leave types, entitlements (edit, Excel import, reset to 0), extra-hours conversion settings",
    "hr.approve_all": "Approve leave / extra hours at any outlet; edit and import leave entitlements",
    "hr.approve_outlet": "Approve leave / extra hours at own outlet",
    "attendance.all": "Attendance for all outlets",
    "attendance.outlet": "Attendance for own outlet: scan staff in / out, day record, remarks, phone approvals",
    # compensation (confidential)
    "commission.rules": "Set commission & service point rules and targets",
    "payroll.view": "View salaries, payroll, commission payouts, payslips and the salary payment list",
    "payroll.manage": "Change salaries, run payroll (commission and unpaid leave included), publish payslips, mark salaries paid",
}

# For the Access control page: features grouped by area, in this order.
AREAS = [
    ("Bookings & clients", ["bookings.all", "bookings.outlet", "bookings.own", "confirmations.review", "clients.assign", "clients.adjust_balance", "payments.edit_method"]),
    ("Invoices & sales", ["invoices.create", "sales.pos", "refund.direct", "refund.with_pin", "pricing.approve",
                          "einvoice.issue", "einvoice.manage"]),
    ("Daily PIN", ["pins.hold", "pins.request"]),
    ("Roster, leave & attendance", ["roster.view", "staff.outlet", "staff.manage", "hr.approve_outlet",
                                    "hr.approve_all", "hr.manage", "attendance.outlet", "attendance.all"]),
    ("Outlets & catalogue", ["outlet.settings", "outlets.manage", "catalog.manage", "promo.manage", "stock.manage", "payments.setup"]),
    ("Reports & audit", ["reports.outlet", "reports.group", "audit.outlet", "audit.all"]),
    ("Salary & payroll (confidential)", ["commission.rules", "payroll.view", "payroll.manage"]),
    ("Administration", ["users.manage", "settings.manage", "duty.always_on"]),
]
OWNER_ONLY_GRANT = {"payroll.view", "payroll.manage"}     # only the Owner can give these to anyone
EVERYONE = {"invoices.create", "sales.pos"}             # every staff member can invoice and take payment

ROLE_CAPS = {
    Role.OWNER: set(CAPS),
    # HQ Admin: does and sees everything except salaries / payroll, which stay with the Owner unless the Owner
    # switches them on for HQ Admin in Access control.
    Role.HQ_ADMIN: set(CAPS) - OWNER_ONLY_GRANT - {"pins.request", "bookings.own"},
    Role.HR_ADMIN: EVERYONE | {"hr.manage", "hr.approve_all", "attendance.all", "staff.manage", "confirmations.review"},
    # Outlet manager: runs her outlet; no payslips / salaries and no control of the daily PIN (she asks HQ for it).
    Role.OUTLET_MANAGER: EVERYONE | {
        "bookings.outlet", "refund.with_pin", "confirmations.review", "pins.request", "outlet.settings", "einvoice.issue",
        "clients.assign", "stock.manage", "payments.edit_method",
        "reports.outlet", "audit.outlet", "staff.outlet", "roster.view", "hr.approve_outlet", "attendance.outlet",
    },
    # Front desk: bookings, payments and the outlet's attendance (scan staff in / out, day record, remarks).
    Role.FRONT_DESK: EVERYONE | {"bookings.outlet", "refund.with_pin", "roster.view", "einvoice.issue", "attendance.outlet"},
    # Staff: her own work (bookings, leave, payslip) plus the outlet roster and who's on leave.
    Role.STAFF: EVERYONE | {"bookings.own", "roster.view"},
    # Accounts / Finance: sales reports, audit trail and invoicing. Salaries & payroll only for the people the Owner
    # puts in the "Payroll" group — not every Finance user.
    Role.ACCOUNTS: EVERYONE | {"reports.group", "audit.all", "einvoice.issue", "einvoice.manage", "payments.edit_method"},
    Role.CLIENT: set(),
}

_ROLE_MEMO = {"at": 0.0, "data": None}
ROLE_MEMO_SECONDS = 5


def reset_role_cache():
    _ROLE_MEMO["at"], _ROLE_MEMO["data"] = 0.0, None
    try:
        from django.core.cache import cache
        cache.delete("access:role-settings")
    except Exception:
        pass


def _role_settings():
    """{role: (added, removed)} from the database, cached briefly (5 s per process, shared via the cache)."""
    if _ROLE_MEMO["data"] is not None and time.monotonic() - _ROLE_MEMO["at"] < ROLE_MEMO_SECONDS:
        return _ROLE_MEMO["data"]
    from django.core.cache import cache
    data = None
    try:
        data = cache.get("access:role-settings")
    except Exception:
        pass
    if data is None:
        from core.models import RoleSetting
        data = {r.role: (set(r.added), set(r.removed)) for r in RoleSetting.objects.all()}
        try:
            cache.set("access:role-settings", data, 300)
        except Exception:
            pass
    _ROLE_MEMO["at"], _ROLE_MEMO["data"] = time.monotonic(), data
    return data


def role_caps(role):
    """A role's features: the built-in defaults as adjusted by HQ. The Owner always has everything."""
    base = set(ROLE_CAPS.get(role, set()))
    if role in (Role.OWNER, Role.CLIENT):
        return base
    added, removed = _role_settings().get(role, (set(), set()))
    return (base | added) - removed

PAYROLL_GROUP = "Payroll"     # preset group (Owner-only) for the Finance people who run payroll


def caps_for(user):
    if not user or not user.is_authenticated or not user.is_active:
        return frozenset()
    caps = role_caps(user.role)
    if user.role != Role.CLIENT and user.pk:
        from core.models import AccessGroup
        for group_caps in AccessGroup.objects.filter(members=user).values_list("caps", flat=True):
            caps |= set(group_caps or [])
    caps |= set(user.extra_caps or [])
    caps -= set(user.revoked_caps or [])
    if getattr(user, "staff_profile", None) is not None and user.role != Role.CLIENT:
        if user.staff_profile.is_beautician:
            caps.add("bookings.own")
    return frozenset(caps & set(CAPS))


def explain(user):
    """For each feature: does this person have it, and why. Used by Access control → Check a person."""
    from core.models import AccessGroup, RoleSetting
    defaults = set(ROLE_CAPS.get(user.role, set()))
    rs = RoleSetting.objects.filter(role=user.role).first()
    added, removed = (set(rs.added), set(rs.removed)) if rs and user.role != Role.OWNER else (set(), set())
    groups = [(g.name, set(g.caps or [])) for g in AccessGroup.objects.filter(members=user)]
    have = caps_for(user)
    out = []
    for area, keys in AREAS:
        for cap in keys:
            why = []
            if cap in defaults and cap not in removed:
                why.append(f"role default ({user.get_role_display()})")
            if cap in removed and cap in defaults:
                why.append(f"switched off for all {user.get_role_display()}")
            if cap in added:
                why.append(f"switched on for all {user.get_role_display()}")
            why += [f"group: {name}" for name, c in groups if cap in c]
            if cap in (user.extra_caps or []):
                why.append("given to this person")
            if cap in (user.revoked_caps or []):
                why.append("removed from this person")
            if not user.is_active:
                why.append("account disabled")
            out.append({"cap": cap, "label": CAPS[cap], "area": area, "allowed": cap in have, "why": why})
    return out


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
