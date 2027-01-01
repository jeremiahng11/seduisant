"""Admins (Owner / HQ Admin) delete a client or staff account. It's refused while something is still open: upcoming
appointments, unpaid invoices, money or treatments still owed either way. Someone with past records (sales,
payments, treatments, payroll, attendance) can't be erased without breaking those records, so the account is
closed instead: login removed, phone number freed, personal details cleared, gone from every list, the name
kept on past records. Someone with no records at all is deleted completely. Everything is audited."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import F, ProtectedError, Q
from django.utils import timezone

from core import audit
from core.errors import BusinessError
from core.models import Role, User

OPEN = ("AWAITING_PAYMENT", "CONFIRMED", "CHECKED_IN", "AWAITING_CLIENT")


def _may(by, user):
    if by.role not in (Role.OWNER, Role.HQ_ADMIN):
        raise BusinessError("forbidden", "Only the Owner or HQ Admin can delete accounts.", 403)
    if user.pk == by.pk:
        raise BusinessError("self", "You can't delete your own account.")
    if user.role == Role.OWNER:
        raise BusinessError("owner", "The Owner account can't be deleted.")
    if user.deleted_at:
        raise BusinessError("already_deleted", "This account was already deleted.")


def _rm(v):
    return f"RM {v:,.2f}"


def check(user):
    """{'blockers': [...], 'warnings': [...], 'has_history': bool, 'kind': 'client'|'staff'}"""
    from bookings.models import Appointment
    blockers, warnings, history = [], [], False
    c = getattr(user, "client", None) if user.role == Role.CLIENT else None
    sp = getattr(user, "staff_profile", None)
    now = timezone.now()
    if c is not None:
        from people.models import LegacyRecord, PackageBalance
        from sales.models import Invoice, ProductOwed
        up = Appointment.objects.filter(client=c, status__in=OPEN).filter(Q(end__gte=now) | Q(status="AWAITING_CLIENT"))
        if up.exists():
            blockers.append(f"{up.count()} appointment(s) still open, the next on "
                            f"{timezone.localtime(up.order_by('start').first().start):%d %b %Y %H:%M}. Cancel or complete them first.")
        unpaid = Invoice.objects.filter(client=c, status__in=["UNPAID", "NEEDS_APPROVAL"]).filter(total__gt=F("paid_amount"))
        if unpaid.exists():
            owed = sum((i.total - i.paid_amount for i in unpaid), Decimal("0"))
            blockers.append(f"{unpaid.count()} unpaid invoice(s), {_rm(owed)} still to pay. Collect or cancel them first.")
        if c.outstanding > 0:
            blockers.append(f"{_rm(c.outstanding)} still owed from the previous system.")
        owing = PackageBalance.objects.filter(client=c, client_owing__gt=0)
        if owing.exists():
            blockers.append(f"{_rm(sum((b.client_owing for b in owing), Decimal('0')))} still owed on packages / treatments.")
        left = PackageBalance.objects.filter(client=c).filter(Q(sessions_left__gt=0) | Q(sessions_locked__gt=0)) \
            .filter(Q(expires__isnull=True) | Q(expires__gte=timezone.localdate()))
        if left.exists():
            n = sum(b.sessions_left + b.sessions_locked for b in left)
            blockers.append(f"{n} treatment session(s) she has bought but not used yet ({left.count()} package/treatment lines).")
        if c.wallet_balance > 0:
            blockers.append(f"{_rm(c.wallet_balance)} in her wallet. Refund or use it first.")
        if c.deposit_balance > 0:
            blockers.append(f"{_rm(c.deposit_balance)} deposit not used yet.")
        po = ProductOwed.objects.filter(client=c, status="ACTIVE", quantity__gt=0)
        if po.exists():
            blockers.append(f"{po.count()} product(s) paid for but not collected.")
        history = (Invoice.objects.filter(client=c).exists() or Appointment.objects.filter(client=c).exists()
                   or LegacyRecord.objects.filter(client=c).exists() or PackageBalance.objects.filter(client=c).exists())
    if sp is not None:
        mine = Appointment.objects.filter(Q(therapist=sp) | Q(performer=sp), status__in=OPEN) \
            .filter(Q(end__gte=now) | Q(status="AWAITING_CLIENT"))
        if mine.exists():
            blockers.append(f"{mine.count()} appointment(s) still assigned to her, the next on "
                            f"{timezone.localtime(mine.order_by('start').first().start):%d %b %Y %H:%M}. "
                            "Give them to another beautician first.")
        from people.models import Client
        n = Client.objects.filter(consultant=sp).count()
        if n:
            warnings.append(f"She is the consultant of {n} client(s); they'll have no consultant until you choose one.")
        from sales.models import LineCredit
        from workforce.models import ClockEvent
        history = history or Appointment.objects.filter(Q(therapist=sp) | Q(performer=sp)).exists() \
            or LineCredit.objects.filter(staff=sp).exists() or ClockEvent.objects.filter(staff=sp).exists()
        try:
            from compensation.models import Payslip
            history = history or Payslip.objects.filter(staff=sp).exists()
        except Exception:
            pass
    return {"kind": "client" if c is not None else "staff", "name": user.name, "blockers": blockers,
            "warnings": warnings, "has_history": bool(history),
            "result": ("closed" if history else "deleted") if not blockers else None}


def _close(user, by):
    """Keep the person on past records, remove everything else."""
    from people.models import Client
    user.is_active = False
    user.deleted_at = timezone.now()
    user.phone = f"~del{user.pk}"[:20]
    user.email = ""
    user.staff_code = None
    user.mfa_secret, user.mfa_enabled = "", False
    user.extra_caps, user.revoked_caps = [], []
    user.set_unusable_password()
    user.save()
    c = Client.objects.filter(user=user).first()
    if c is not None:
        c.ic_number_enc, c.ic_last4, c.ic_hash = "", "", ""
        c.save(update_fields=["ic_number_enc", "ic_last4", "ic_hash"])
        c.tagged_staff.clear()
    sp = getattr(user, "staff_profile", None)
    if sp is not None:
        Client.objects.filter(consultant=sp).update(consultant=None)
    try:
        from workforce.models import Device
        Device.objects.filter(user=user).delete()
    except Exception:
        pass
    try:
        from core.models import PushSubscription
        PushSubscription.objects.filter(user=user).delete()
    except Exception:
        pass


def delete(user, by, reason=""):
    _may(by, user)
    info = check(user)
    if info["blockers"]:
        raise BusinessError("cannot_delete", "This account can't be deleted yet: " + " ".join(info["blockers"]),
                            extra={"blockers": info["blockers"]})
    snapshot = {"name": user.name, "role": user.role, "phone_last4": (user.phone or "")[-4:],
                "code": getattr(getattr(user, "client", None), "code", "") or user.staff_code or "", "reason": reason[:200]}
    result, eid = "closed", user.pk
    with transaction.atomic():
        if not info["has_history"]:
            try:
                with transaction.atomic():
                    user.delete()
                    result = "deleted"
            except (ProtectedError, IntegrityError):
                result = "closed"
        if result == "closed":
            user = User.objects.get(pk=eid)
            _close(user, by)
        audit.log("user.delete" if result == "deleted" else "user.close", actor=by, entity="User",
                  entity_id=eid, before=snapshot,
                  after={"result": result, "warnings": info["warnings"]})
    return {"result": result, "warnings": info["warnings"]}


# ---------------------------------------------------------------- resignation
def resign(user, by, last_day, note=""):
    """Staff leaving: set (or clear, with last_day=None) her last working day. She keeps working and signing in until
    then; the day after, her login stops by itself. Roster days after it are removed. Her records, commission and
    payslips stay; she's still included in payroll for the month she leaves."""
    from bookings.models import Appointment
    from people.models import Shift
    if not (by.role in (Role.OWNER, Role.HQ_ADMIN) or by.has_cap("hr.manage")):
        raise BusinessError("forbidden", "Only HR, the Owner or HQ Admin can record a resignation.", 403)
    sp = getattr(user, "staff_profile", None)
    if sp is None or user.role == Role.CLIENT:
        raise BusinessError("not_staff", "Only staff accounts can resign.")
    if user.role == Role.OWNER or user.pk == by.pk:
        raise BusinessError("forbidden", "This account can't be set to leave here.", 403)
    before = {"last_day": sp.last_day, "active": user.is_active}
    today = timezone.localdate()
    removed, warnings = 0, []
    with transaction.atomic():
        sp.last_day, sp.leaving_note = last_day, (note or "")[:200]
        sp.save(update_fields=["last_day", "leaving_note"])
        if last_day is None:
            if not user.is_active and user.deleted_at is None:
                user.is_active = True                     # resignation withdrawn
                user.save(update_fields=["is_active"])
        else:
            gone = Shift.objects.filter(staff=sp, date__gt=last_day).exclude(kind=Shift.Kind.LEAVE)
            removed = gone.count()
            gone.delete()
            after = Appointment.objects.filter(Q(therapist=sp) | Q(performer=sp), status__in=OPEN,
                                               start__date__gt=last_day)
            if after.exists():
                warnings.append(f"{after.count()} appointment(s) after her last day are still assigned to her "
                                "(e.g. " + ", ".join(f"{timezone.localtime(a.start):%d %b}" for a in after.order_by('start')[:3])
                                + "). Give them to another beautician.")
            from people.models import Client
            n = Client.objects.filter(consultant=sp).count()
            if n:
                warnings.append(f"She is the consultant of {n} client(s). Choose a new consultant for them "
                                "(Clients → Link consultants, or on each profile).")
            if last_day < today and user.is_active:
                user.is_active = False
                user.save(update_fields=["is_active"])
        audit.log("staff.resign" if last_day else "staff.resign_withdrawn", actor=by, outlet=user.outlet_id,
                  entity="User", entity_id=user.pk, before=before,
                  after={"name": user.name, "last_day": last_day, "note": note[:200], "roster_days_removed": removed,
                         "active": user.is_active})
    return {"last_day": last_day, "active": user.is_active, "roster_days_removed": removed, "warnings": warnings}


def deactivate_leavers():
    """Nightly: staff past their last working day can no longer sign in."""
    today = timezone.localdate()
    n = 0
    for u in User.objects.filter(is_active=True, staff_profile__last_day__lt=today).exclude(role=Role.OWNER):
        u.is_active = False
        u.save(update_fields=["is_active"])
        audit.log("staff.left", entity="User", entity_id=u.pk, after={"name": u.name, "last_day": u.staff_profile.last_day})
        n += 1
    return n
