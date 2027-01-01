"""Booking lifecycle, availability, stand-ins and the Dual Confirmation flow."""
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from bookings.models import Appointment, AppointmentItem, TreatmentConfirmation
from catalog.models import Service
from core import audit, conf, pins
from core import currency
from core.errors import BusinessError
from core.models import Closure, OperatingHours, Role, User
from core.notify import notify
from people.models import PackageBalance, SessionLedger, Shift, StaffProfile

S = Appointment.Status


# ---------------------------------------------------------------------
# Staff notifications: the beautician doing the treatment, plus the outlet's manager and front desk
# ---------------------------------------------------------------------
def _summary(appt):
    names = ", ".join(i.service.name for i in appt.items.select_related("service"))
    return f"{appt.client.user.name} · {names} · {timezone.localtime(appt.start):%a %d %b, %H:%M} · {appt.outlet.name}"


def notify_staff(appt, kind, title, exclude=None, extra_users=()):
    targets = {}
    doer = appt.doer
    if doer:
        targets[doer.user_id] = doer.user
    for u in extra_users:
        targets[u.pk] = u
    for u in User.objects.filter(outlet_id=appt.outlet_id, is_active=True,
                                 role__in=[Role.OUTLET_MANAGER, Role.FRONT_DESK]):
        targets[u.pk] = u
    if exclude is not None:
        targets.pop(exclude.pk, None)
    body = _summary(appt)
    for u in targets.values():
        notify(u, kind, title, body, appointment=appt.pk, date=timezone.localtime(appt.start).date().isoformat())
    return len(targets)


def _tz():
    return timezone.get_current_timezone()


def _code():
    return f"A{timezone.localdate():%y%m%d}{secrets.token_hex(2).upper()}"


# =====================================================================
# Availability
# =====================================================================
def _day_window(outlet, day):
    closure = Closure.objects.filter(outlet=outlet, date=day).first()
    hours = OperatingHours.objects.filter(outlet=outlet, weekday=day.weekday()).first()
    if not hours or not hours.is_open or (closure and not closure.opens):
        return None
    opens = closure.opens if closure else hours.opens
    closes = closure.closes if closure else hours.closes
    return hours, datetime.combine(day, opens, tzinfo=_tz()), datetime.combine(day, closes, tzinfo=_tz())


def staff_window(staff, outlet, day, outlet_open, outlet_close, shift="unset"):
    if shift == "unset":
        shift = Shift.objects.filter(staff=staff, date=day).first()
    if shift is None:
        # No roster entry: home-outlet staff work outlet hours (keeps booking usable before rosters are set).
        return (outlet_open, outlet_close) if staff.user.outlet_id == outlet.pk else None
    if shift.outlet_id != outlet.pk:
        return None
    if shift.kind == Shift.Kind.LEAVE and shift.half in ("AM", "PM"):
        # half-day leave: works the other half of the day
        lo = datetime.combine(day, shift.start, tzinfo=_tz()) if shift.start else outlet_open
        hi = datetime.combine(day, shift.end, tzinfo=_tz()) if shift.end else outlet_close
        mid = datetime.combine(day, time(13, 0), tzinfo=_tz())
        lo, hi = (max(lo, mid), hi) if shift.half == "AM" else (lo, min(hi, mid))
        lo, hi = max(outlet_open, lo), min(outlet_close, hi)
        return (lo, hi) if lo < hi else None
    if shift.kind not in (Shift.Kind.WORK, Shift.Kind.STAND_IN):
        return None
    return (max(outlet_open, datetime.combine(day, shift.start, tzinfo=_tz())),
            min(outlet_close, datetime.combine(day, shift.end, tzinfo=_tz())))


def busy_intervals(staff, day, exclude_id=None):
    start = datetime.combine(day, time.min, tzinfo=_tz())
    qs = Appointment.objects.filter(
        Q(performer=staff) | Q(performer__isnull=True, therapist=staff),
        status__in=Appointment.ACTIVE, start__gte=start, start__lt=start + timedelta(days=1))
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    return [(a.start, a.end) for a in qs.only("start", "end")]


def qualified_staff(outlet, service):
    base = StaffProfile.objects.filter(is_beautician=True, user__is_active=True).select_related("user")
    return [s for s in base.filter(Q(qualified_services=service) | Q(qualified_services__isnull=True)).distinct()]


def bump_availability():
    """Invalidate cached availability after any booking change."""
    from django.core.cache import cache
    try:
        cache.incr("avail:ver")
    except ValueError:
        cache.set("avail:ver", 1, None)


def availability(outlet, service, day, therapist=None, now=None, minutes=None):
    """Return [{"time": "HH:MM", "staff": [ids]}] of bookable start times. Cached briefly; 4 queries regardless of staff count."""
    from django.core.cache import cache
    key = f"avail:{cache.get('avail:ver', 0)}:{outlet.pk}:{service.pk}:{day}:{getattr(therapist, 'pk', 0)}:{minutes or 0}"
    if now is None:
        hit = cache.get(key)
        if hit is not None:
            return [x for x in hit if datetime.fromisoformat(x["start"]) > timezone.now()]
    now = now or timezone.now()
    win = _day_window(outlet, day)
    if not win:
        return []
    hours, o_open, o_close = win
    last_start = o_close - timedelta(minutes=hours.last_booking_minutes_before_close)
    need = timedelta(minutes=max(service.duration_min, int(minutes or 0)))   # several treatments: their total time
    buffer = timedelta(minutes=service.buffer_min or outlet.buffer_minutes)
    step = timedelta(minutes=outlet.slot_minutes)
    br = None
    if hours.break_start and hours.break_end:
        br = (datetime.combine(day, hours.break_start, tzinfo=_tz()), datetime.combine(day, hours.break_end, tzinfo=_tz()))
    staff_list = [therapist] if therapist else qualified_staff(outlet, service)
    ids = [s.pk for s in staff_list]
    shifts = {sh.staff_id: sh for sh in Shift.objects.filter(staff_id__in=ids, date=day)}
    d0 = datetime.combine(day, time.min, tzinfo=_tz())
    busy = {}
    for a in Appointment.objects.filter(Q(performer_id__in=ids) | Q(performer__isnull=True, therapist_id__in=ids),
                                        status__in=Appointment.ACTIVE, start__gte=d0,
                                        start__lt=d0 + timedelta(days=1)).only("start", "end", "performer_id", "therapist_id"):
        busy.setdefault(a.performer_id or a.therapist_id, []).append((a.start, a.end))
    slots = {}
    for st in staff_list:
        sw = staff_window(st, outlet, day, o_open, o_close, shifts.get(st.pk))
        if not sw:
            continue
        mine = busy.get(st.pk, [])
        t = sw[0]
        while t <= min(last_start, sw[1] - need):
            end = t + need
            clash = any(t < b_end + buffer and b_start < end + buffer for b_start, b_end in mine)
            if br and t < br[1] and br[0] < end:
                clash = True
            if t > now and not clash:
                slots.setdefault(t, []).append(st.pk)
            t += step
    out = [{"time": timezone.localtime(k).strftime("%H:%M"), "start": k.isoformat(), "staff": v}
           for k, v in sorted(slots.items())]
    cache.set(key, out, 20)
    return out


def _assert_free(staff, start, end, exclude_id=None):
    if staff is None:           # beautician pending: assigned later
        return
    buffer = timedelta(minutes=10)
    for b_start, b_end in busy_intervals(staff, timezone.localtime(start).date(), exclude_id):
        if start < b_end + buffer and b_start < end + buffer:
            raise BusinessError("slot_taken", f"{staff.user.name} is not free at that time", 409)


# =====================================================================
# Create, pay, cancel, reschedule
# =====================================================================
def _invoice_services(inv, by, sessions=None):
    """What an invoice books for this visit: [(service, price, balance)].
    A treatment bought once is booked as it is. A treatment bought several times (5 × Eye Treatment) goes into her
    balance and only the sessions chosen for this visit are booked (1 unless staff choose more); the rest wait for
    later bookings. A package books its first session. Sessions are used up only when the treatment is confirmed.
    sessions: {service_id: how many to book now}."""
    from sales.models import InvoiceLine
    from sales.services import issue_service_sessions
    want = {}
    for k, v in (sessions or {}).items():
        try:
            want[int(k)] = int(v)
        except (TypeError, ValueError):
            raise BusinessError("bad_sessions", "Choose how many sessions to book")
    lines = [l for l in inv.lines.select_related("service", "package__service").order_by("pk")
             if not (l.service_id and l.service.is_deposit)]          # a deposit isn't a treatment to book
    booked = {}
    for l in lines:
        if l.item_type == InvoiceLine.ItemType.SERVICE and l.qty > 1:
            n = want.get(l.service_id, 1)
            if not 1 <= n <= l.qty:
                raise BusinessError("bad_sessions", f"{l.service.name}: book 1 to {l.qty} sessions now")
            booked[l.service_id] = booked.get(l.service_id, 0) + n
    balances = issue_service_sessions(inv, by, booked)
    out = []
    for l in lines:
        if l.item_type == InvoiceLine.ItemType.SERVICE:
            if l.pk in balances:        # bought several times, or bought once earlier and now booked
                bal = balances[l.pk]
                n = min(want.get(l.service_id, 1), l.qty)
                if bal.sessions_left < n:
                    raise BusinessError("no_sessions", f"{l.service.name}: only {bal.sessions_left} sessions can be booked now")
                out += [(l.service, Decimal("0"), bal)] * n
            else:
                out += [(l.service, l.unit_price, None)] * max(l.qty, 1)
        elif l.item_type == InvoiceLine.ItemType.PACKAGE:
            out.append((l.package.service, Decimal("0"), None))
    return out


def booked_sessions(bal):
    """Sessions of a balance already booked for upcoming visits (used up only once the treatment is confirmed)."""
    return AppointmentItem.objects.filter(package_balance=bal, appointment__status__in=[
        S.AWAITING_PAYMENT, S.CONFIRMED, S.CHECKED_IN]).count()


def _check_range(start, end):
    if end <= start:
        raise BusinessError("bad_time", "The end time must be after the start time")
    if start.minute % 5 or end.minute % 5 or start.second or end.second:
        raise BusinessError("bad_time", "Times go in 5-minute steps (e.g. 2:05, 2:10)")
    if (end - start) > timedelta(hours=10):
        raise BusinessError("bad_time", "A booking can't be longer than 10 hours")


@transaction.atomic
def attach_invoice(appt, inv, by):
    """A booking made before she chose her treatment: the invoice staff create later is linked to it, and its
    treatments become the booking's treatments (for service points and the beautician's day)."""
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if inv.client_id != appt.client_id:
        raise BusinessError("wrong_client", "The invoice is for a different client than the booking")
    if appt.status in (S.CANCELLED, S.RELEASED, S.NO_SHOW):
        raise BusinessError("cannot_change", "That booking was cancelled")
    if not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == appt.outlet_id)
            or by.has_cap("bookings.own") or by.has_cap("sales.pos")):
        raise BusinessError("forbidden", "You cannot change this booking", 403)
    added = []
    if not appt.items.exists():
        for svc, price, bal in _invoice_services(inv, by):
            AppointmentItem.objects.create(appointment=appt, service=svc, price=price, service_points=svc.points(),
                                           package_balance=bal)
            added.append(svc.name)
    type(inv).objects.filter(pk=inv.pk).update(appointment=appt)
    audit.log("booking.invoice_attached", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              after={"invoice": inv.code, "treatments_added": added})
    return appt
@transaction.atomic
def book_for_invoice(inv, therapist, start, end, by, pin=None, notes="", sessions=None, backdate=False):
    """Staff book a slot together with an invoice: the treatments (and package sessions) on the invoice, at a time
    range they choose in 5-minute steps. The invoice is paid at the outlet, so the booking itself owes nothing."""
    from sales.models import InvoiceLine
    if inv.client is None:
        raise BusinessError("client_required", "Choose the client to book for")
    start, end = timezone.localtime(start), timezone.localtime(end)
    if end <= start:
        raise BusinessError("bad_time", "The end time must be after the start time")
    if start.minute % 5 or end.minute % 5 or start.second or end.second:
        raise BusinessError("bad_time", "Times go in 5-minute steps (e.g. 2:05, 2:10)")
    if (end - start) > timedelta(hours=10):
        raise BusinessError("bad_time", "A booking can't be longer than 10 hours")
    outlet = inv.outlet
    if not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == outlet.pk)
            or by.has_cap("bookings.own")):
        raise BusinessError("forbidden", "You cannot book at this outlet", 403)
    past = start <= timezone.now()
    if past and not backdate:
        raise BusinessError("in_past", "That time has already passed")
    if past:
        pins.authorise_backdate(by, outlet.pk, pin, "booking", start)
    same_day = start.date() == timezone.localdate() and not past
    if same_day:
        pins.authorise(by, outlet.pk, pin, "bookings.all", "same_day_booking")
    services_ = _invoice_services(inv, by, sessions)
    if not services_:
        raise BusinessError("nothing_to_book", "Add a treatment or package to the invoice to book a slot")
    if therapist is not None:
        StaffProfile.objects.select_for_update().get(pk=therapist.pk)
    _assert_free(therapist, start, end)
    appt = Appointment.objects.create(
        code=_code(), client=inv.client, outlet=outlet, therapist=therapist, start=start, end=end, status=S.CONFIRMED,
        source=Appointment.Source.STAFF, created_by=by, same_day=same_day, amount_due=Decimal("0"),
        notes=(notes or f"Booked with invoice {inv.code}")[:500])
    for svc, price, bal in services_:
        AppointmentItem.objects.create(appointment=appt, service=svc, price=price, service_points=svc.points(),
                                       package_balance=bal)
    type(inv).objects.filter(pk=inv.pk).update(appointment=appt)
    transaction.on_commit(bump_availability)
    audit.log("booking.create_with_invoice", actor=by, outlet=outlet, entity="Appointment", entity_id=appt.pk,
              after={"invoice": inv.code, "client": f"{inv.client.user.name} ({inv.client.code})",
                     "services": [x[0].name for x in services_], "beautician": therapist.user.name if therapist else "Pending",
                     "start": start, "end": end, "same_day": same_day, "backdated": past},
              pin_used=(same_day and not by.has_cap("bookings.all")) or (past and by.role not in (Role.OWNER, Role.HQ_ADMIN)))
    if not past:            # a back-dated booking is a record of a past visit: nobody needs telling
        notify(inv.client.user, "booking_confirmed", "Booking confirmed",
               f"{outlet.name} · {start:%a %d %b, %I:%M %p}–{end:%I:%M %p}" + (f" with {therapist.user.name}" if therapist else ""),
               appointment=appt.pk)
        notify_staff(appt, "booking_new", "New booking", exclude=by)
    return appt

@transaction.atomic
def create_booking(*, client, outlet, therapist, start, items, by, pin=None, standin_requested=False, notes="", end=None,
                   backdate=False):
    """items: [{"service_id", "package_balance_id"?}]. Client bookings can never be same-day.
    Staff may give the end time themselves (5-minute steps), and may book with no treatment yet when the client
    hasn't decided: the treatment is added later with the invoice."""
    is_staff = by.role != Role.CLIENT
    if therapist is None and not is_staff:
        raise BusinessError("therapist_required", "Choose your beautician")
    start = timezone.localtime(start)
    if end is not None:
        if not is_staff:
            raise BusinessError("forbidden", "The end time is set by the treatments", 403)
        end = timezone.localtime(end)
        _check_range(start, end)
    if not items and (not is_staff or end is None):
        raise BusinessError("items_required", "Choose a treatment" if not is_staff else
                            "Choose the end time for a booking without a treatment")
    today = timezone.localdate()
    past = start <= timezone.now()
    if past and not (is_staff and backdate):
        raise BusinessError("in_past", "That time has already passed")
    same_day = start.date() == today and not past
    if same_day and not is_staff:
        raise BusinessError("no_same_day", "Same-day bookings are made by the outlet. Please call or WhatsApp us.")
    if same_day:
        pins.authorise(by, outlet.pk, pin, "bookings.all", "same_day_booking")
    if is_staff and not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == outlet.pk)
                         or by.has_cap("bookings.own")):
        raise BusinessError("forbidden", "You cannot book at this outlet", 403)
    if past:
        pins.authorise_backdate(by, outlet.pk, pin, "booking", start)

    if therapist is not None:
        StaffProfile.objects.select_for_update().get(pk=therapist.pk)  # serialise bookings for this beautician
    services, total_min, amount = [], 0, Decimal("0")
    for it in items:
        svc = Service.objects.get(pk=it["service_id"], is_active=True)
        if not svc.outlets.filter(pk=outlet.pk).exists():
            raise BusinessError("not_at_outlet", f"{svc.name} is not offered at {outlet.name}")
        bal = None
        if not is_staff and not it.get("package_balance_id"):
            if conf.get("CLIENT_BOOK_OWNED_ONLY"):
                raise BusinessError("own_sessions_only", f"Book {svc.name} with a session from My packages. "
                                                         "Ask the outlet to add treatments for you.")
            if not svc.bookable_in_app:
                raise BusinessError("consult_only", f"{svc.name} is booked after a consultation")
        if it.get("package_balance_id"):
            bal = PackageBalance.objects.select_for_update().get(pk=it["package_balance_id"], client=client, service=svc)
            if bal.sessions_left < 1 or (bal.expires and bal.expires < start.date()):
                raise BusinessError("no_sessions", f"No sessions left on your {svc.name} package")
            if bal.sessions_left - booked_sessions(bal) - sum(1 for _, b in services if b and b.pk == bal.pk) < 1:
                raise BusinessError("no_sessions", f"All your {svc.name} sessions are already booked")
        services.append((svc, bal))
        total_min += svc.duration_min
        if not bal:
            amount += svc.normal_price
    end = end or start + timedelta(minutes=total_min)
    _assert_free(therapist, start, end)
    undecided = not services

    if undecided or past:
        status, due = S.CONFIRMED, None          # nothing to pay yet (or a record of a past visit)
    elif amount == 0:
        status, due = S.CONFIRMED, None
    elif not conf.get("ONLINE_PAYMENTS"):
        status, due = S.CONFIRMED, None          # paid at the outlet; stays unpaid until staff mark it paid
    elif is_staff:
        release = start - timedelta(days=int(conf.get("STAFF_BOOKING_RELEASE_DAYS")))
        due = max(release, min(timezone.now() + timedelta(hours=2), start))
        status = S.AWAITING_PAYMENT
    else:
        status, due = S.AWAITING_PAYMENT, timezone.now() + timedelta(minutes=int(conf.get("CLIENT_PAYMENT_HOLD_MINUTES")))
    appt = Appointment.objects.create(
        code=_code(), client=client, outlet=outlet, therapist=therapist, start=start, end=end, status=status,
        source=Appointment.Source.STAFF if is_staff else Appointment.Source.APP, created_by=by, same_day=same_day,
        amount_due=amount, payment_due_at=due, paid_at=timezone.now() if amount == 0 and not undecided else None,
        standin_requested=standin_requested, notes=(notes or ("Treatment to be decided" if undecided else ""))[:500])
    for svc, bal in services:
        AppointmentItem.objects.create(appointment=appt, service=svc, package_balance=bal,
                                       price=Decimal("0") if bal else svc.normal_price, service_points=svc.points())
    transaction.on_commit(bump_availability)
    audit.log("booking.create" if not is_staff else "booking.create_by_staff", actor=by, outlet=outlet,
              entity="Appointment", entity_id=appt.pk,
              after={"client": f"{client.user.name} ({client.code})", "services": [svc.name for svc, _ in services],
                     "beautician": therapist.user.name if therapist else "Pending", "outlet": outlet.name, "start": start,
                     "booked_by": f"{by.name} ({by.get_role_display()})", "source": appt.source,
                     "status": status, "same_day": same_day, "amount": amount,
                     "packages_used": sum(1 for _, bal in services if bal), "end": end,
                     "treatment_to_decide": undecided, "backdated": past},
              pin_used=(same_day and not by.has_cap("bookings.all")) or (past and by.role not in (Role.OWNER, Role.HQ_ADMIN)))
    if past:
        return appt                              # a back-dated booking: a record of a past visit, nobody needs telling
    if is_staff:   # HQ admins see every booking staff make for clients
        hq = User.objects.filter(role=Role.HQ_ADMIN, is_active=True).exclude(pk=by.pk)
        for admin in hq:
            notify(admin, "booking_by_staff", f"{by.name} booked for {client.user.name}",
                   f"{', '.join(svc.name for svc, _ in services) or 'Treatment to be decided'} · {timezone.localtime(start):%a %d %b, %H:%M} · "
                   f"{therapist.user.name if therapist else 'Beautician pending'} · {outlet.name}", appointment=appt.pk,
                   date=timezone.localtime(start).date().isoformat())
    if undecided:
        notify(client.user, "booking_confirmed", "Booking confirmed",
               f"{outlet.name} · {start:%a %d %b, %I:%M %p}–{end:%I:%M %p}" + (f" with {therapist.user.name}" if therapist else "") + ". "
               "We'll go through your treatment with you at the outlet.", appointment=appt.pk)
    if status == S.CONFIRMED and amount > 0:
        notify(client.user, "booking_confirmed", "Booking confirmed",
               f"{outlet.name} · {start:%a %d %b, %I:%M %p}–{end:%I:%M %p} · pay {currency.fmt(amount)} at the outlet",
               appointment=appt.pk)
    if is_staff and status == S.AWAITING_PAYMENT:
        notify(client.user, "payment_request", "Please pay to confirm your booking",
               f"{outlet.name} · {start:%a %d %b, %I:%M %p} · {currency.fmt(amount)}", appointment=appt.pk)
    if is_staff or status == S.CONFIRMED:   # app bookings awaiting payment are announced once paid
        notify_staff(appt, "booking_new", "New booking" + (" · awaiting payment" if status == S.AWAITING_PAYMENT else ""),
                     exclude=by)
    return appt


@transaction.atomic
def pay_booking(appt, by, method="FPX", provider_ref="", items=None, rounding=None):
    """Client pays (or staff records payment). Creates the invoice and confirms the slot."""
    from sales import services as sales
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    unpaid_confirmed = appt.status in (S.CONFIRMED, S.CHECKED_IN, S.AWAITING_CLIENT, S.COMPLETED) and appt.paid_at is None \
        and appt.amount_due > 0
    if appt.status != S.AWAITING_PAYMENT and not unpaid_confirmed:
        raise BusinessError("not_awaiting_payment", "This booking is not waiting for payment")
    if appt.payment_due_at and appt.payment_due_at < timezone.now() and appt.source == Appointment.Source.APP:
        raise BusinessError("hold_expired", "Your slot hold expired. Please choose the time again.", 410)
    # An invoice already made for this booking (e.g. at the desk) is the one paid; never a second bill.
    inv = appt.invoices.filter(status="UNPAID").order_by("pk").first()
    if inv is None:
        lines = [{"item_type": "SERVICE", "item_id": i.service_id, "qty": 1, "unit_price": i.price,
                  "credits": [{"staff_id": appt.doer.pk, "share": 100}] if appt.doer else []}
                 for i in appt.items.filter(package_balance__isnull=True)]
        inv = sales.create_invoice(outlet=appt.outlet, client=appt.client, channel="APP" if by.role == Role.CLIENT else "POS",
                                   lines=lines, by=by, appointment=appt)
    due = inv.total - inv.paid_amount
    if rounding not in (None, "", 0, "0") and not items:
        due += Decimal(str(rounding))
    sales.record_payment(inv, method, due, provider_ref, by=by, items=items, rounding=rounding)
    if unpaid_confirmed:
        appt.paid_at = timezone.now()
        appt.save(update_fields=["paid_at"])
        audit.log("booking.paid", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk)
        return appt
    appt.status, appt.paid_at = S.CONFIRMED, timezone.now()
    appt.save(update_fields=["status", "paid_at"])
    audit.log("booking.paid", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk)
    notify(appt.client.user, "booking_confirmed", "You're confirmed!",
           f"{timezone.localtime(appt.start):%a %d %b, %I:%M %p} at {appt.outlet.name}", appointment=appt.pk)
    if appt.source == Appointment.Source.APP:
        notify_staff(appt, "booking_new", "New booking from the app", exclude=by)
    else:
        notify_staff(appt, "booking_paid", "Booking paid · confirmed", exclude=by)
    return appt


def _staff_change_allowed(by, appt, pin, action):
    if by.role == Role.CLIENT:
        if appt.client.user_id != by.pk:
            raise BusinessError("forbidden", "Not your booking", 403)
        hours = int(conf.get("FREE_CHANGE_HOURS"))
        if appt.start - timezone.now() < timedelta(hours=hours):
            raise BusinessError("too_late", f"Changes within {hours} hours must be made by the outlet")
        return "policy"
    if not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == appt.outlet_id)):
        raise BusinessError("forbidden", "Not your outlet", 403)
    return pins.authorise(by, appt.outlet_id, pin, "bookings.all", action, "Appointment", appt.pk)


@transaction.atomic
def cancel_booking(appt, by, reason, pin=None):
    from people.models import Client
    from sales.models import Invoice, Refund
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    # staff can also cancel after check-in (e.g. she left before the treatment); nothing has been used yet then
    ok = (S.AWAITING_PAYMENT, S.CONFIRMED) + ((S.CHECKED_IN,) if by.role != Role.CLIENT else ())
    if appt.status not in ok:
        raise BusinessError("cannot_cancel", "This booking can no longer be cancelled")
    if not (reason or "").strip():
        raise BusinessError("reason_required", "Give a reason for cancelling")
    how = _staff_change_allowed(by, appt, pin, "cancel")
    before = appt.status
    appt.status, appt.cancelled_at, appt.cancel_reason = S.CANCELLED, timezone.now(), reason[:200]
    appt.save(update_fields=["status", "cancelled_at", "cancel_reason"])
    if how == "policy":  # client cancelling in time: paid amount back to wallet automatically
        for inv in appt.invoices.filter(status=Invoice.Status.PAID):
            left = inv.total - inv.refunded
            if left > 0:
                Refund.objects.create(invoice=inv, amount=left, method=Refund.Method.WALLET, reason="Client cancelled in time",
                                      authorised_by=by, authorisation="policy", is_full=True)
                for line in inv.lines.all():
                    line.refunded = line.amount
                    line.save(update_fields=["refunded"])
                inv.refunded = inv.total
                inv.save(update_fields=["refunded"])
                Client.objects.filter(pk=appt.client_id).update(wallet_balance=F("wallet_balance") + left)
    transaction.on_commit(bump_availability)
    audit.log("booking.cancel", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              before={"status": before}, after={"reason": reason, "authorisation": how}, pin_used=how == "pin")
    if by.role != Role.CLIENT:
        when = timezone.localtime(appt.start)
        notify(appt.client.user, "booking_cancelled", "Your booking was cancelled",
               f"{appt.outlet.name} · {when:%a %d %b, %I:%M %p}. Reason: {reason}"[:300], appointment=appt.pk)
    if before in (S.CONFIRMED, S.CHECKED_IN) or by.role != Role.CLIENT:
        notify_staff(appt, "booking_cancelled", "Booking cancelled", exclude=by)
    return appt


@transaction.atomic
def reschedule(appt, by, new_start, pin=None, therapist=None):
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if appt.status not in (S.AWAITING_PAYMENT, S.CONFIRMED):
        raise BusinessError("cannot_change", "This booking can no longer be changed")
    # only the beautician changes (same time): that's a change of beautician, not a move
    only_doer = (therapist is not None and therapist != appt.therapist
                 and timezone.localtime(new_start) == timezone.localtime(appt.start))
    how = _staff_change_allowed(by, appt, pin, "change_beautician" if only_doer else "reschedule")
    new_start = timezone.localtime(new_start)
    if by.role == Role.CLIENT and new_start.date() <= timezone.localdate():
        raise BusinessError("no_same_day", "Same-day bookings are made by the outlet")
    if new_start.date() == timezone.localdate() and how == "policy":
        raise BusinessError("no_same_day", "Same-day changes are made by the outlet")
    therapist = therapist or appt.therapist
    if therapist is not None:
        StaffProfile.objects.select_for_update().get(pk=therapist.pk)
    dur = appt.end - appt.start
    _assert_free(therapist, new_start, new_start + dur, exclude_id=appt.pk)
    before = {"start": appt.start, "therapist": appt.therapist_id}
    appt.start, appt.end, appt.therapist = new_start, new_start + dur, therapist
    appt.staff_reminder_sent_at = None
    appt.save(update_fields=["start", "end", "therapist", "staff_reminder_sent_at"])
    transaction.on_commit(bump_availability)
    audit.log("booking.reschedule", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              before=before, after={"start": new_start, "therapist": therapist.pk if therapist else None}, pin_used=how == "pin")
    old = StaffProfile.objects.select_related("user").filter(pk=before["therapist"]).first()
    notify_staff(appt, "booking_changed", "Booking moved", exclude=by,
                 extra_users=[old.user] if old and therapist and old.pk != therapist.pk else [])
    if by.role != Role.CLIENT:
        notify(appt.client.user, "booking_changed", "Your booking was moved",
               f"{timezone.localtime(new_start):%a %d %b, %I:%M %p} at {appt.outlet.name}", appointment=appt.pk)
    return appt


@transaction.atomic
def assign_standin(appt, standin, by, pin=None):
    """Stand-in performs the treatment; commission and service points follow the performer."""
    from sales.models import LineCredit
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if not (by.has_cap("bookings.all") or (by.has_cap("staff.outlet") and by.outlet_id == appt.outlet_id)):
        raise BusinessError("forbidden", "Only the outlet manager or HQ can assign a stand-in", 403)
    how = pins.authorise(by, appt.outlet_id, pin, "bookings.all", "assign_standin", "Appointment", appt.pk)
    StaffProfile.objects.select_for_update().get(pk=standin.pk)
    _assert_free(standin, appt.start, appt.end, exclude_id=appt.pk)
    old = appt.doer
    if old is None:
        raise BusinessError("no_beautician", "This booking has no beautician yet: assign one instead")
    appt.performer, appt.standin_requested = standin, False
    appt.save(update_fields=["performer", "standin_requested"])
    LineCredit.objects.filter(line__invoice__appointment=appt, line__item_type="SERVICE", staff=old).update(staff=standin)
    transaction.on_commit(bump_availability)
    audit.log("booking.standin", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              before={"performer": old.pk}, after={"performer": standin.pk, "authorisation": how})
    notify(standin.user, "standin", "You're covering a booking", f"{appt.code} · {timezone.localtime(appt.start):%a %d %b %H:%M}")
    notify(appt.client.user, "standin", "Your therapist has changed",
           f"{standin.user.name} will take care of you", appointment=appt.pk)
    return appt


def check_in(appt, by):
    if appt.status != S.CONFIRMED:
        raise BusinessError("not_confirmed", "Only paid, confirmed bookings can be checked in")
    if timezone.localtime(appt.start).date() != timezone.localdate():
        raise BusinessError("not_today", "Check-in is only possible on the appointment day")
    appt.status, appt.checked_in_at = S.CHECKED_IN, timezone.now()
    appt.save(update_fields=["status", "checked_in_at"])
    audit.log("booking.checkin", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk)
    return appt


@transaction.atomic
def mark_no_show(appt, by, note=""):
    """The client didn't come. Nothing is used from her package (sessions are only used once a treatment is
    confirmed), so the booked sessions are free to book again. Payments stay as they are."""
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if by.role == Role.CLIENT or not (by.has_cap("bookings.all") or (
            by.has_cap("bookings.outlet") and by.outlet_id == appt.outlet_id)):
        raise BusinessError("forbidden", "Only the front desk, the outlet manager or HQ can mark a no-show", 403)
    if appt.status not in (S.CONFIRMED,):
        raise BusinessError("cannot_no_show", "Only confirmed bookings that haven't been checked in can be marked as no-show")
    if appt.start > timezone.now():
        raise BusinessError("not_started", "A booking can be marked as no-show only after its start time")
    appt.status, appt.cancel_reason = S.NO_SHOW, (note or "No-show")[:200]
    appt.save(update_fields=["status", "cancel_reason"])
    kept = [i.service.name for i in appt.items.select_related("service") if i.package_balance_id]
    transaction.on_commit(bump_availability)
    audit.log("booking.no_show", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              before={"status": S.CONFIRMED}, after={"status": S.NO_SHOW, "note": note, "sessions_kept": kept})
    notify_staff(appt, "booking_no_show", "Client didn't come", exclude=by)
    return appt


# =====================================================================
# Dual Confirmation
# =====================================================================
def _balance_summary(appt):
    out = []
    for i in appt.items.select_related("service", "package_balance"):
        out.append({"treatment": i.service.name, "from_package": bool(i.package_balance_id),
                    "sessions_left": i.package_balance.sessions_left if i.package_balance_id else None,
                    "sessions_total": i.package_balance.sessions_total if i.package_balance_id else None})
    return out


@transaction.atomic
def beautician_confirm(appt, user):
    """Step 1: the beautician who did the treatment confirms it. Package sessions are deducted (held)."""
    appt = Appointment.objects.select_for_update().select_related("client__user").get(pk=appt.pk)
    sp = getattr(user, "staff_profile", None)
    if appt.doer is None:
        raise BusinessError("no_beautician", "Assign the beautician to this booking first")
    if sp is None or appt.doer.pk != sp.pk:
        raise BusinessError("not_assigned", "Only the beautician assigned to this appointment can confirm it", 403)
    if appt.status not in (S.CHECKED_IN, S.CONFIRMED) or appt.start > timezone.now():
        raise BusinessError("not_started", "The treatment has not started yet")
    for item in appt.items.select_related("package_balance"):
        if item.package_balance_id:
            bal = PackageBalance.objects.select_for_update().get(pk=item.package_balance_id)
            if bal.sessions_left < 1:
                raise BusinessError("no_sessions", "No sessions left on this package")
            bal.sessions_left -= 1
            bal.save(update_fields=["sessions_left"])
            SessionLedger.objects.create(balance=bal, delta=-1, kind=SessionLedger.Kind.HELD, appointment=appt, by=user)
    deadline = timezone.now() + timedelta(hours=int(conf.get("CLIENT_CONFIRM_HOURS")))
    TreatmentConfirmation.objects.create(appointment=appt, beautician=sp, beautician_confirmed_at=timezone.now(),
                                         summary={"items": _balance_summary(appt), "beautician": user.name},
                                         client_deadline=deadline)
    appt.status = S.AWAITING_CLIENT
    appt.save(update_fields=["status"])
    audit.log("treatment.beautician_confirm", actor=user, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk)
    notify(appt.client.user, "confirm_treatment", "Please confirm your treatment",
           "Check the treatment and your remaining sessions, then tap Confirm.", appointment=appt.pk)
    return appt


def _finalise(appt, verified_by_review=False):
    SessionLedger.objects.filter(appointment=appt, kind=SessionLedger.Kind.HELD).update(kind=SessionLedger.Kind.FINAL)
    appt.items.update(sp_status=AppointmentItem.SPStatus.ELIGIBLE, sp_verified_at=timezone.now())
    appt.status = S.COMPLETED
    appt.save(update_fields=["status"])


@transaction.atomic
def client_confirm(appt, user):
    """Step 2: the client confirms. Only now does the service point claim become eligible."""
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if appt.client.user_id != user.pk:
        raise BusinessError("forbidden", "Not your appointment", 403)
    c = TreatmentConfirmation.objects.select_for_update().get(appointment=appt)
    if c.status != TreatmentConfirmation.Status.AWAITING_CLIENT:
        raise BusinessError("not_awaiting", "This treatment is not awaiting your confirmation")
    c.status, c.client_confirmed_at = TreatmentConfirmation.Status.VERIFIED, timezone.now()
    c.save(update_fields=["status", "client_confirmed_at"])
    _finalise(appt)
    audit.log("treatment.client_confirm", actor=user, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk)
    return appt


@transaction.atomic
def client_confirm_at_desk(appt, by, phone_last4):
    """The client confirms her treatment in person at the outlet (e.g. a first trial with no app yet). Recorded by
    the front desk or a manager, not by the beautician who did it; the client keys in the last 4 digits of her
    mobile number as her confirmation. Service points then count, as with an app confirmation."""
    appt = Appointment.objects.select_for_update().select_related("client__user").get(pk=appt.pk)
    if by.role == Role.CLIENT or not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet")
                                                                     and by.outlet_id == appt.outlet_id)):
        raise BusinessError("forbidden", "Only the front desk, the outlet manager or HQ can record this", 403)
    doer = appt.doer
    if doer is not None and doer.user_id == by.pk:
        raise BusinessError("not_by_beautician", "The beautician who did the treatment can't confirm it for the client. "
                                                 "Ask the front desk or the manager.", 403)
    c = TreatmentConfirmation.objects.select_for_update().filter(appointment=appt).first()
    if c is None or c.status != TreatmentConfirmation.Status.AWAITING_CLIENT:
        raise BusinessError("not_awaiting", "The beautician hasn't marked this treatment done yet")
    phone = appt.client.contact_phone if appt.client.user.phone.startswith("~") else appt.client.user.phone
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) < 4 or "".join(ch for ch in phone_last4 if ch.isdigit()) != digits[-4:]:
        raise BusinessError("wrong_digits", "Those aren't the last 4 digits of her mobile number")
    c.status, c.client_confirmed_at = TreatmentConfirmation.Status.VERIFIED, timezone.now()
    c.save(update_fields=["status", "client_confirmed_at"])
    _finalise(appt)
    audit.log("treatment.client_confirm_desk", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              after={"client": appt.client.code, "beautician": doer.pk if doer else None})
    return appt


def _notify_reviewers(appt, title, body):
    for u in User.objects.filter(Q(role=Role.OUTLET_MANAGER, outlet=appt.outlet) | Q(role=Role.HR_ADMIN),
                                 is_active=True):
        notify(u, "treatment_flag", title, body, appointment=appt.pk)


@transaction.atomic
def client_dispute(appt, user, reason):
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if appt.client.user_id != user.pk:
        raise BusinessError("forbidden", "Not your appointment", 403)
    c = TreatmentConfirmation.objects.select_for_update().get(appointment=appt)
    if c.status != TreatmentConfirmation.Status.AWAITING_CLIENT:
        raise BusinessError("not_awaiting", "This treatment is not awaiting your confirmation")
    c.status, c.dispute_reason, c.disputed_at = TreatmentConfirmation.Status.DISPUTED, reason[:500], timezone.now()
    c.save()
    appt.status = S.FLAGGED
    appt.save(update_fields=["status"])
    audit.log("treatment.client_dispute", actor=user, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              after={"reason": reason})
    _notify_reviewers(appt, f"Treatment disputed · {appt.code}", reason)
    return appt


def flag_unconfirmed():
    """Worker job: no client response within the window -> flagged for HR / manager review."""
    n = 0
    for c in TreatmentConfirmation.objects.filter(status=TreatmentConfirmation.Status.AWAITING_CLIENT,
                                                  client_deadline__lt=timezone.now()).select_related("appointment"):
        with transaction.atomic():
            c.status = TreatmentConfirmation.Status.NO_RESPONSE
            c.save(update_fields=["status"])
            Appointment.objects.filter(pk=c.appointment_id).update(status=S.FLAGGED)
            audit.log("treatment.no_response", entity="Appointment", entity_id=c.appointment_id,
                      outlet=c.appointment.outlet_id)
            _notify_reviewers(c.appointment, f"Client did not confirm · {c.appointment.code}", "Please review")
            n += 1
    return n


@transaction.atomic
def resolve_flag(appt, by, verified, note):
    by.require("confirmations.review")
    if by.role == Role.OUTLET_MANAGER and by.outlet_id != appt.outlet_id:
        raise BusinessError("forbidden", "Not your outlet", 403)
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    c = TreatmentConfirmation.objects.select_for_update().get(appointment=appt)
    if c.status not in (TreatmentConfirmation.Status.DISPUTED, TreatmentConfirmation.Status.NO_RESPONSE):
        raise BusinessError("not_flagged", "This treatment is not flagged")
    if not note.strip():
        raise BusinessError("note_required", "Add a review note")
    c.reviewed_by, c.reviewed_at, c.review_note = by, timezone.now(), note[:500]
    if verified:
        c.status = TreatmentConfirmation.Status.RESOLVED_VERIFIED
        _finalise(appt)
    else:
        c.status = TreatmentConfirmation.Status.RESOLVED_REVERSED
        for e in SessionLedger.objects.filter(appointment=appt, kind=SessionLedger.Kind.HELD):
            PackageBalance.objects.filter(pk=e.balance_id).update(sessions_left=F("sessions_left") + 1)
            SessionLedger.objects.create(balance_id=e.balance_id, delta=1, kind=SessionLedger.Kind.REVERSED,
                                         appointment=appt, by=by)
        appt.items.update(sp_status=AppointmentItem.SPStatus.REJECTED)
        appt.status, appt.cancel_reason = S.CANCELLED, "Treatment not verified on review"
        appt.save(update_fields=["status", "cancel_reason"])
    c.save()
    audit.log("treatment.review." + ("verified" if verified else "reversed"), actor=by, outlet=appt.outlet_id,
              entity="Appointment", entity_id=appt.pk, after={"note": note})
    return appt


# =====================================================================
# Scheduled jobs
# =====================================================================
def send_payment_reminders():
    days = int(conf.get("STAFF_BOOKING_REMINDER_DAYS"))
    qs = Appointment.objects.filter(status=S.AWAITING_PAYMENT, source=Appointment.Source.STAFF,
                                    reminder_sent_at__isnull=True, start__lte=timezone.now() + timedelta(days=days),
                                    start__gt=timezone.now()).select_related("client__user", "outlet")
    n = 0
    for a in qs:
        notify(a.client.user, "payment_reminder", "Payment reminder",
               f"Pay {currency.fmt(a.amount_due)} to keep your {timezone.localtime(a.start):%a %d %b %I:%M %p} booking at {a.outlet.name}",
               appointment=a.pk)
        Appointment.objects.filter(pk=a.pk).update(reminder_sent_at=timezone.now())
        n += 1
    return n


def remind_staff_upcoming():
    """Remind the beautician shortly before each confirmed appointment (default 60 min)."""
    now = timezone.now()
    soon = now + timedelta(minutes=int(conf.get("STAFF_REMINDER_MINUTES")))
    n = 0
    qs = Appointment.objects.filter(status__in=[S.CONFIRMED, S.CHECKED_IN], start__gt=now, start__lte=soon,
                                    staff_reminder_sent_at__isnull=True).select_related(
        "client__user", "outlet", "therapist__user", "performer__user")
    for a in qs:
        if not Appointment.objects.filter(pk=a.pk, staff_reminder_sent_at__isnull=True).update(staff_reminder_sent_at=now):
            continue  # another run already claimed it
        mins = max(1, int((a.start - now).total_seconds() // 60))
        if a.doer is None:
            continue
        notify(a.doer.user, "booking_upcoming", f"Next appointment in {mins} min", _summary(a),
               appointment=a.pk, date=timezone.localtime(a.start).date().isoformat())
        n += 1
    return n


def staff_daily_digest():
    """08:00 summary of the day for every beautician with bookings."""
    from collections import defaultdict
    today = timezone.localdate()
    per = defaultdict(list)
    for a in Appointment.objects.filter(start__date=today, status__in=[S.CONFIRMED, S.AWAITING_PAYMENT]).select_related(
            "client__user", "therapist__user", "performer__user", "outlet").order_by("start"):
        if a.doer is not None:
            per[a.doer.user].append(a)
    for user, appts in per.items():
        first = appts[0]
        notify(user, "booking_digest", f"Today: {len(appts)} appointment{'s' if len(appts) > 1 else ''}",
               f"First at {timezone.localtime(first.start):%H:%M} · {first.client.user.name} · {first.outlet.name}",
               date=today.isoformat())
    return len(per)


def release_unpaid():
    n = 0
    for a in Appointment.objects.filter(status=S.AWAITING_PAYMENT, payment_due_at__lt=timezone.now()).select_related("client__user"):
        Appointment.objects.filter(pk=a.pk, status=S.AWAITING_PAYMENT).update(status=S.RELEASED)
        audit.log("booking.released", entity="Appointment", entity_id=a.pk, outlet=a.outlet_id)
        bump_availability()
        if a.source == Appointment.Source.STAFF:
            notify(a.client.user, "booking_released", "Booking released", "It was not paid in time.", appointment=a.pk)
        n += 1
    return n


@transaction.atomic
def assign_beautician(appt, by, therapist):
    """A booking made with the beautician pending (the client has no beautician yet): choose her now."""
    appt = Appointment.objects.select_for_update().select_related("client__user").get(pk=appt.pk)
    if not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == appt.outlet_id)):
        raise BusinessError("forbidden", "You cannot change this booking", 403)
    if appt.status not in (S.AWAITING_PAYMENT, S.CONFIRMED, S.CHECKED_IN):
        raise BusinessError("cannot_change", "This booking can no longer be changed")
    if appt.therapist_id and appt.therapist_id == therapist.pk:
        return appt
    if appt.therapist_id:
        raise BusinessError("has_beautician", "This booking already has a beautician: use stand-in or reschedule")
    StaffProfile.objects.select_for_update().get(pk=therapist.pk)
    _assert_free(therapist, appt.start, appt.end, exclude_id=appt.pk)
    appt.therapist = therapist
    appt.save(update_fields=["therapist"])
    from sales.models import LineCredit, InvoiceLine
    # treatments on the booking's invoice with no sales credit yet go to her
    for line in InvoiceLine.objects.filter(invoice__appointment=appt, item_type="SERVICE"):
        if not LineCredit.objects.filter(line=line).exists():
            LineCredit.objects.create(line=line, staff=therapist, share=Decimal("100"))
    transaction.on_commit(bump_availability)
    audit.log("booking.assign_beautician", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              after={"beautician": therapist.user.name})
    notify(therapist.user, "booking_new", "New booking", _summary(appt), appointment=appt.pk)
    notify(appt.client.user, "booking_confirmed", "Your beautician",
           f"{therapist.user.name} will take care of you", appointment=appt.pk)
    return appt


@transaction.atomic
def add_sessions(appt, by, balance_ids):
    """Booked with 'Decide later' and she has now chosen: book sessions from treatments she has already bought onto
    this visit (no new invoice). Sessions are used only once the treatment is confirmed, as for any booking."""
    from people.models import PackageBalance
    appt = Appointment.objects.select_for_update().get(pk=appt.pk)
    if by.role == Role.CLIENT or not (by.has_cap("bookings.all") or (by.has_cap("bookings.outlet") and by.outlet_id == appt.outlet_id)
                                      or by.has_cap("bookings.own")):
        raise BusinessError("forbidden", "You cannot change bookings at this outlet", 403)
    if appt.status not in (S.AWAITING_PAYMENT, S.CONFIRMED, S.CHECKED_IN):
        raise BusinessError("bad_status", "Treatments can only be added before the visit is done")
    ids = [int(x) for x in (balance_ids or []) if str(x).strip().isdigit()]
    if not ids:
        raise BusinessError("items_required", "Choose at least one of her treatments")
    added = []
    for bid in ids:
        bal = PackageBalance.objects.select_for_update().select_related("service").filter(pk=bid, client=appt.client).first()
        if bal is None:
            raise BusinessError("not_found", "That treatment isn't in her account", 404)
        svc = bal.service
        if not svc.outlets.filter(pk=appt.outlet_id).exists():
            raise BusinessError("not_at_outlet", f"{svc.name} is not offered at {appt.outlet.name}")
        if bal.expires and bal.expires < timezone.localtime(appt.start).date():
            raise BusinessError("no_sessions", f"Her {svc.name} expired on {bal.expires:%d %b %Y}")
        if bal.sessions_left - booked_sessions(bal) < 1:
            raise BusinessError("no_sessions", f"All her {svc.name} sessions are already booked or used")
        AppointmentItem.objects.create(appointment=appt, service=svc, package_balance=bal, price=Decimal("0"),
                                       service_points=svc.points())
        added.append(svc.name)
    if appt.notes == "Treatment to be decided":
        appt.notes = ""
        appt.save(update_fields=["notes"])
    transaction.on_commit(bump_availability)
    audit.log("booking.add_sessions", actor=by, outlet=appt.outlet_id, entity="Appointment", entity_id=appt.pk,
              after={"client": f"{appt.client.user.name} ({appt.client.code})", "added": added, "from_her_packages": True})
    return appt
