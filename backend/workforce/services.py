import hashlib
import hmac
import math
import time
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core import audit, conf
from core.errors import BusinessError
from core.notify import notify
from workforce.models import (ClockEvent, Device, ExtraHoursClaim, ExtraHoursPermission, LeaveEntitlement, LeaveRequest, LeaveType,
                              TimeCreditEntry, TimeOffUse)


# =====================================================================
# Extra working hours & time-off credit
# =====================================================================
def credit_hours_for(minutes: int) -> Decimal:
    """30 min = 0.5 h, 1 h = 1 h, 2 h = 2 h. Under 30 minutes earns nothing. Rounds down to the half hour."""
    if minutes < int(conf.get("EXTRA_HOURS_MIN_MINUTES")):
        return Decimal("0")
    return (Decimal(minutes) / Decimal(30)).to_integral_value(rounding=ROUND_FLOOR) * Decimal("0.5")


def _day_clock(staff, day):
    events = ClockEvent.objects.filter(staff=staff, at__date=day,
                                       result__in=[ClockEvent.Result.ACCEPTED, ClockEvent.Result.CORRECTED])
    ins = events.filter(kind=ClockEvent.Kind.IN).order_by("at").values_list("at", flat=True).first()
    outs = events.filter(kind=ClockEvent.Kind.OUT).order_by("-at").values_list("at", flat=True).first()
    return ins, outs


def evaluate_claim(staff, appointment):
    """Apply the policy and return a dict ready to save as an ExtraHoursClaim (status + reason + minutes)."""
    from bookings.models import Appointment
    from people.models import Shift

    tz = timezone.get_current_timezone()
    day = timezone.localtime(appointment.start).date()
    out = dict(date=day, extra_minutes=0, credit_hours=Decimal("0"), reason="")

    if appointment.doer is None or appointment.doer.pk != staff.pk:
        return {**out, "status": ExtraHoursClaim.Status.INELIGIBLE,
                "reason": "Appointment is not assigned to you"}
    shift = Shift.objects.filter(staff=staff, date=day, kind__in=[Shift.Kind.WORK, Shift.Kind.STAND_IN]).first()
    clock_in, clock_out = _day_clock(staff, day)
    out.update(scheduled_start=shift.start if shift else None, scheduled_end=shift.end if shift else None,
               clock_in=clock_in, clock_out=clock_out)
    if appointment.status in (Appointment.Status.CANCELLED, Appointment.Status.RELEASED):
        return {**out, "status": ExtraHoursClaim.Status.NEEDS_VERIFICATION,
                "reason": "Appointment was cancelled — manager must verify work was performed"}
    if not shift or not shift.start or not shift.end:
        return {**out, "status": ExtraHoursClaim.Status.INELIGIBLE, "reason": "No scheduled shift that day"}
    if not clock_in or not clock_out:
        return {**out, "status": ExtraHoursClaim.Status.INELIGIBLE,
                "reason": "Actual clock-in and clock-out records are required"}

    s_start = datetime.combine(day, shift.start, tzinfo=tz)
    s_end = datetime.combine(day, shift.end, tzinfo=tz)
    buffer = timedelta(minutes=int(conf.get("EXTRA_HOURS_BUFFER_MINUTES")))
    # Additional work = time the appointment ran outside the shift, limited to what the clock proves.
    after = max(timedelta(0), min(appointment.end + buffer, clock_out) - s_end)
    before = max(timedelta(0), s_start - max(appointment.start, clock_in))
    minutes = int((after + before).total_seconds() // 60)
    out["extra_minutes"] = minutes
    if minutes <= 0:
        return {**out, "status": ExtraHoursClaim.Status.INELIGIBLE,
                "reason": "No actual additional work outside the scheduled shift"}
    hours = credit_hours_for(minutes)
    if hours == 0:
        return {**out, "status": ExtraHoursClaim.Status.INELIGIBLE,
                "reason": f"Only {minutes} min — at least {conf.get('EXTRA_HOURS_MIN_MINUTES')} min needed"}
    return {**out, "status": ExtraHoursClaim.Status.PENDING, "credit_hours": hours}


def submit_claim(staff, appointment, note=""):
    if ExtraHoursClaim.objects.filter(staff=staff, appointment=appointment).exists():
        raise BusinessError("duplicate_claim", "You already claimed extra hours for this appointment")
    data = evaluate_claim(staff, appointment)
    claim = ExtraHoursClaim.objects.create(staff=staff, appointment=appointment, note=note[:200], **data)
    audit.log("extra_hours.submit", actor=staff.user, outlet=appointment.outlet_id, entity="ExtraHoursClaim",
              entity_id=claim.pk, after={"status": claim.status, "minutes": claim.extra_minutes,
                                         "hours": claim.credit_hours})
    return claim


def _can_approve(user, staff):
    return user.has_cap("hr.approve_all") or (user.has_cap("hr.approve_outlet") and user.outlet_id == staff.user.outlet_id)


@transaction.atomic
def decide_claim(claim, by, approve, verified_minutes=None, note=""):
    claim = ExtraHoursClaim.objects.select_for_update().get(pk=claim.pk)
    if not _can_approve(by, claim.staff):
        raise BusinessError("forbidden", "You cannot approve claims for this staff member", 403)
    if by.pk == claim.staff.user_id:
        raise BusinessError("self_approval", "You cannot approve your own claim", 403)
    if claim.status not in (ExtraHoursClaim.Status.PENDING, ExtraHoursClaim.Status.NEEDS_VERIFICATION):
        raise BusinessError("not_pending", "This claim is not awaiting a decision")
    if approve and claim.status == ExtraHoursClaim.Status.NEEDS_VERIFICATION:
        if verified_minutes is None:
            raise BusinessError("verify_minutes", "Enter the verified extra minutes for a cancelled appointment")
        claim.extra_minutes = int(verified_minutes)
        claim.credit_hours = credit_hours_for(claim.extra_minutes)
        if claim.credit_hours == 0:
            raise BusinessError("too_short", "Verified time is under the 30-minute minimum")
    claim.status = ExtraHoursClaim.Status.APPROVED if approve else ExtraHoursClaim.Status.REJECTED
    claim.decided_by, claim.decided_at = by, timezone.now()
    if note:
        claim.reason = note[:200]
    claim.save()
    if approve:
        TimeCreditEntry.objects.create(staff=claim.staff, kind=TimeCreditEntry.Kind.EARNED,
                                       hours=claim.credit_hours, claim=claim, by=by)
    notify(claim.staff.user, "extra_hours", "Extra hours " + ("approved" if approve else "rejected"),
           f"{claim.credit_hours} h credit" if approve else (note or ""))
    audit.log("extra_hours." + ("approve" if approve else "reject"), actor=by, outlet=claim.staff.user.outlet_id,
              entity="ExtraHoursClaim", entity_id=claim.pk, after={"hours": claim.credit_hours})
    return claim


def credit_balance(staff):
    return TimeCreditEntry.objects.filter(staff=staff).aggregate(s=Sum("hours"))["s"] or Decimal("0")


def request_time_off(staff, kind, date, hours, note=""):
    hours = Decimal(str(hours))
    if hours <= 0 or hours % Decimal("0.5"):
        raise BusinessError("bad_hours", "Use time in half-hour steps")
    pending = TimeOffUse.objects.filter(staff=staff, status=TimeOffUse.Status.PENDING).aggregate(s=Sum("hours"))["s"] or 0
    if hours + pending > credit_balance(staff):
        raise BusinessError("insufficient_credit", "Not enough extra-hours credit")
    return TimeOffUse.objects.create(staff=staff, kind=kind, date=date, hours=hours, note=note[:200])


@transaction.atomic
def decide_time_off(use, by, approve):
    use = TimeOffUse.objects.select_for_update().get(pk=use.pk)
    if not _can_approve(by, use.staff) or by.pk == use.staff.user_id:
        raise BusinessError("forbidden", "Manager approval required", 403)
    if use.status != TimeOffUse.Status.PENDING:
        raise BusinessError("not_pending", "Already decided")
    if approve and use.hours > credit_balance(use.staff):
        raise BusinessError("insufficient_credit", "Not enough extra-hours credit")
    use.status = TimeOffUse.Status.APPROVED if approve else TimeOffUse.Status.REJECTED
    use.decided_by, use.decided_at = by, timezone.now()
    use.save()
    if approve:
        TimeCreditEntry.objects.create(staff=use.staff, kind=TimeCreditEntry.Kind.USED, hours=-use.hours, use=use, by=by)
    audit.log("time_off." + ("approve" if approve else "reject"), actor=by, outlet=use.staff.user.outlet_id,
              entity="TimeOffUse", entity_id=use.pk)
    return use


@transaction.atomic
def convert_to_pay(staff, hours, by, year, month):
    """HR Admin only, and only for employees whose hidden permission allows payment."""
    from compensation.models import PayItem
    by.require("hr.manage")
    perm = ExtraHoursPermission.objects.filter(staff=staff).first()
    if not perm or perm.mode != ExtraHoursPermission.Mode.TIME_OFF_OR_PAY:
        raise BusinessError("not_allowed", "This employee can only use extra hours as time-off credit", 403)
    hours = Decimal(str(hours))
    if hours <= 0 or hours > credit_balance(staff):
        raise BusinessError("insufficient_credit", "Not enough extra-hours credit")
    if not perm.hourly_rate:
        raise BusinessError("no_rate", "Set an hourly rate for this employee first")
    TimeCreditEntry.objects.create(staff=staff, kind=TimeCreditEntry.Kind.CONVERTED_PAY, hours=-hours, by=by)
    item = PayItem.objects.create(staff=staff, year=year, month=month, kind=PayItem.Kind.OVERTIME,
                                  label=f"Extra hours paid ({hours} h)",
                                  amount=(hours * perm.hourly_rate).quantize(Decimal("0.01")), created_by=by)
    audit.log("extra_hours.convert_pay", actor=by, outlet=staff.user.outlet_id, entity="StaffProfile",
              entity_id=staff.pk, after={"hours": hours})
    return item


# =====================================================================
# Attendance: clock in only at the outlet
# =====================================================================
def kiosk_token(outlet_id, at=None):
    window = int((at or time.time()) // int(conf.get("KIOSK_QR_WINDOW_SECONDS")))
    sig = hmac.new(settings.SECRET_KEY.encode(), f"kiosk:{outlet_id}:{window}".encode(), hashlib.sha256).hexdigest()[:20]
    return f"{outlet_id}.{window}.{sig}"


def kiosk_token_valid(outlet_id, token):
    """Only the code on screen right now works (it changes every minute), so a photo or screenshot of it sent to
    someone else stops working within the minute. A few seconds' grace covers a scan made as the code changed."""
    now = time.time()
    win = int(conf.get("KIOSK_QR_WINDOW_SECONDS"))
    grace = int(conf.get("KIOSK_QR_GRACE_SECONDS"))
    if hmac.compare_digest(kiosk_token(outlet_id, now), token or ""):
        return True
    return now % win < grace and hmac.compare_digest(kiosk_token(outlet_id, now - win), token or "")


def staff_qr_token(staff, at=None):
    """The staff member's own clock-in QR: her ID and the moment it was made, signed. Works for 30 seconds, once."""
    import secrets as _secrets
    t = int(at or time.time())
    nonce = _secrets.token_hex(4)
    sig = hmac.new(settings.SECRET_KEY.encode(), f"staffqr:{staff.pk}:{t}:{nonce}".encode(), hashlib.sha256).hexdigest()[:24]
    return f"SQ.{staff.pk}.{t}.{nonce}.{sig}"


def staff_qr_check(token):
    """(staff_id, None) when the code is genuine, unused and under 30 seconds old; (None, reason) otherwise."""
    from django.core.cache import cache
    try:
        kind, sid, t, nonce, sig = str(token or "").strip().split(".")
        sid, t = int(sid), int(t)
    except ValueError:
        return None, "That isn't a staff clock-in code"
    if kind != "SQ":
        return None, "That isn't a staff clock-in code"
    good = hmac.new(settings.SECRET_KEY.encode(), f"staffqr:{sid}:{t}:{nonce}".encode(), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(good, sig):
        return None, "That code isn't genuine"
    age = time.time() - t
    if age > int(conf.get("STAFF_QR_SECONDS")) or age < -5:
        return None, "That code has expired. Ask her to show the live code on her phone (it changes every 30 seconds)."
    if not cache.add(f"staffqr:used:{sig}", 1, 120):
        return None, "That code was already used. Ask her to show the new code."
    return sid, None


def next_kind(staff):
    """What her next clock should be today: in, out, or back from a break."""
    last = ClockEvent.objects.filter(staff=staff, at__date=timezone.localdate(),
                                     result__in=[ClockEvent.Result.ACCEPTED, ClockEvent.Result.CORRECTED]).order_by("-at").first()
    if last is None or last.kind == ClockEvent.Kind.OUT:
        return ClockEvent.Kind.IN
    if last.kind == ClockEvent.Kind.BREAK_START:
        return ClockEvent.Kind.BREAK_END
    return ClockEvent.Kind.OUT


def clock_by_scan(scanner, outlet, token, kind=None, ip=None):
    """The outlet manager / front desk scans the QR on a staff member's phone to clock her in or out."""
    from people.models import Shift, StaffProfile
    sid, why = staff_qr_check(token)
    if sid is None:
        raise BusinessError("bad_code", why)
    staff = StaffProfile.objects.select_related("user").filter(pk=sid, user__is_active=True).first()
    if staff is None:
        raise BusinessError("bad_code", "That staff member isn't active")
    if staff.user_id == scanner.pk:
        raise BusinessError("own_code", "You can't scan your own code. Another manager or the front desk scans it.")
    from people.outlets import works_at
    if not works_at(staff, outlet.pk) and not scanner.has_cap("attendance.all"):
        raise BusinessError("not_this_outlet", f"{staff.user.name} isn't from {outlet.name} or rostered here today")
    kind = (kind or next_kind(staff)).upper()
    if kind not in ClockEvent.Kind.values:
        raise BusinessError("bad_kind", "Choose clock in, clock out or a break")
    checks = {"qr": {"ok": True, "detail": "Her own live QR (30 s)"},
              "scanned_by": {"ok": True, "detail": f"Scanned by {scanner.name} ({scanner.get_role_display()})"}}
    ev = ClockEvent.objects.create(staff=staff, outlet=outlet, kind=kind, at=timezone.now(), checks=checks,
                                   result=ClockEvent.Result.ACCEPTED, ip=ip)
    audit.log(f"clock.{kind.lower()}.scanned", actor=scanner, outlet=outlet, entity="ClockEvent", entity_id=ev.pk,
              after={"staff": staff.user.name, "staff_id": staff.pk, "kind": kind, "scanned_by": scanner.name})
    notify(staff.user, "clock", {"IN": "Clocked in", "OUT": "Clocked out", "BREAK_START": "Break started",
                                 "BREAK_END": "Back from break"}[kind],
           f"{timezone.localtime(ev.at):%H:%M} at {outlet.name} · scanned by {scanner.name}")
    return ev


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return int(2 * r * math.asin(math.sqrt(a)))


def device_hash(raw):
    return hashlib.sha256(f"{settings.SECRET_KEY}:{raw}".encode()).hexdigest()


def register_first_phone(user, device_id):
    """Her Device for this phone/browser. Until she has clocked in successfully from a phone once, the phone she uses
    is registered automatically (so an earlier failed try from another browser — e.g. Safari before adding the app to
    the iPhone home screen, which keeps separate storage — doesn't lock her out). After that, a different phone or
    browser needs her manager's approval."""
    if not device_id:
        return None
    h = device_hash(device_id)
    dev = Device.objects.filter(user=user, device_hash=h).first()
    if dev and dev.approved:
        return dev
    used = ClockEvent.objects.filter(staff__user=user, result=ClockEvent.Result.ACCEPTED).exclude(checks__has_key="scanned_by").exists()
    if used:
        return dev
    if dev is None:
        dev = Device.objects.create(user=user, device_hash=h, label="First phone", approved=True)
    else:
        dev.approved, dev.label = True, dev.label or "First phone"
        dev.save(update_fields=["approved", "label"])
    return dev


def clock(staff, outlet, kind, *, lat, lng, accuracy, ip, qr, device_id, selfie=None, mock_location=False):
    """Every check must pass at the same moment. Failures are stored as BLOCKED and the manager is told."""
    checks = {}
    dist = None
    if outlet.latitude is None or outlet.longitude is None:
        # the live QR on the front-desk tablet already proves she's at the outlet; set the outlet's map
        # location (Outlets) to check her distance as well
        checks["location"] = {"ok": True, "detail": "Outlet map location not set — not checked"}
    elif lat is not None:
        dist = haversine_m(float(lat), float(lng), float(outlet.latitude), float(outlet.longitude))
        allow = outlet.geofence_m + min(int(accuracy or 0), 50)
        checks["location"] = {"ok": dist <= allow and not mock_location, "distance_m": dist,
                              "detail": "Mock location detected" if mock_location else f"{dist} m from outlet"}
    else:
        checks["location"] = {"ok": False, "detail": "Location unavailable — turn on location for the browser"}
    if outlet.network_ips:
        checks["network"] = {"ok": ip in outlet.network_ips, "detail": "Outlet Wi-Fi" if ip in outlet.network_ips
                             else "Not on the outlet network"}
    checks["qr"] = {"ok": kiosk_token_valid(outlet.pk, qr), "detail": "Live outlet QR" if kiosk_token_valid(outlet.pk, qr)
                    else "QR missing or expired"}
    dev = register_first_phone(staff.user, device_id)
    checks["device"] = {"ok": bool(dev and dev.approved),
                        "detail": "Registered phone" if dev and dev.approved else
                        "Not her registered phone or browser — a manager can approve it in Attendance → Phones waiting"}
    provider = conf.get("FACE_MATCH_PROVIDER")
    need_selfie = str(conf.get("CLOCK_SELFIE_REQUIRED")).lower() in ("1", "true")
    checks["face"] = {"ok": selfie is not None or not need_selfie,
                      "detail": "Selfie captured" if selfie else ("Selfie required" if need_selfie else "No selfie (not required)"),
                      "provider": provider}
    ok = all(c["ok"] for c in checks.values())
    ev = ClockEvent.objects.create(staff=staff, outlet=outlet, kind=kind, at=timezone.now(), checks=checks,
                                   result=ClockEvent.Result.ACCEPTED if ok else ClockEvent.Result.BLOCKED,
                                   distance_m=dist, ip=ip, selfie=selfie)
    if not dev and device_id:
        Device.objects.get_or_create(user=staff.user, device_hash=device_hash(device_id), defaults={"label": "New phone"})
    if not ok:
        from core.models import Role, User
        failed = ", ".join(k for k, v in checks.items() if not v["ok"])
        for m in User.objects.filter(role=Role.OUTLET_MANAGER, outlet=outlet, is_active=True):
            notify(m, "clock_blocked", f"Blocked clock-in · {staff.user.name}", f"Failed: {failed}", event=ev.pk)
    audit.log(f"clock.{kind.lower()}.{'ok' if ok else 'blocked'}", actor=staff.user, outlet=outlet,
              entity="ClockEvent", entity_id=ev.pk, after=checks)
    return ev


# =====================================================================
# Leave
# =====================================================================
def mark_roster(req):
    """Show the leave on the duty roster: each day becomes that leave (AM / PM for half days), keeping the shift
    times so the other half of a half day is still worked and a rejected / cancelled request can restore them."""
    from people.models import Shift
    d = req.starts
    while d <= req.ends:
        sh = Shift.objects.filter(staff=req.staff, date=d).first()
        if sh is None:
            Shift.objects.create(staff=req.staff, date=d, outlet_id=req.staff.user.outlet_id or Shift.objects.filter(
                staff=req.staff).values_list("outlet_id", flat=True).first(), kind=Shift.Kind.LEAVE,
                leave_request=req, half=req.half if req.half_day else "", published=True)
        else:
            sh.kind, sh.leave_request, sh.half = Shift.Kind.LEAVE, req, (req.half if req.half_day else "")
            sh.save(update_fields=["kind", "leave_request", "half"])
        d += timedelta(days=1)
    from bookings.services import bump_availability
    transaction.on_commit(bump_availability)


def unmark_roster(req):
    """Leave no longer applies: give back the shift that was there, or clear the day."""
    from people.models import Shift
    for sh in Shift.objects.filter(staff=req.staff, kind=Shift.Kind.LEAVE, date__gte=req.starts, date__lte=req.ends) \
            .filter(models_q(req)):
        if sh.start and sh.end:
            sh.kind, sh.leave_request, sh.half = Shift.Kind.WORK, None, ""
            sh.save(update_fields=["kind", "leave_request", "half"])
        else:
            sh.delete()
    from bookings.services import bump_availability
    transaction.on_commit(bump_availability)


def models_q(req):
    from django.db.models import Q
    return Q(leave_request=req) | Q(leave_request__isnull=True)


def leave_days(starts, ends, half_day):
    if half_day:
        return Decimal("0.5")
    return Decimal((ends - starts).days + 1)


@transaction.atomic
def apply_leave(staff, leave_type, starts, ends, half_day=False, reason="", document=None, by=None, half=""):
    """Staff apply for themselves; HQ or the outlet manager can also record leave for their staff."""
    by = by or staff.user
    on_behalf = by.pk != staff.user_id
    if on_behalf and not _can_approve(by, staff):
        raise BusinessError("forbidden", "You can only record leave for your own outlet's staff", 403)
    if ends < starts:
        raise BusinessError("bad_dates", "End date is before start date")
    earliest = timezone.localdate() + timedelta(days=leave_type.notice_days) if leave_type.notice_days else None
    short_notice = bool(earliest and starts < earliest)
    if short_notice and not on_behalf:
        n = leave_type.notice_days
        span = f"{n // 7} weeks" if n % 7 == 0 and n >= 14 else f"{n} days"
        raise BusinessError("short_notice", f"{leave_type.name} must be applied for at least {span} ({n} days) before it "
                            f"starts, so the earliest date is {earliest:%d %b %Y}. For sudden illness apply for MC; "
                            "for an emergency, Emergency leave.", extra={"earliest": earliest.isoformat(), "notice_days": n})
    if leave_type.needs_document and not document and not on_behalf:
        raise BusinessError("document_required", f"{leave_type.name} needs a supporting document")
    overlap = LeaveRequest.objects.filter(staff=staff, status__in=[LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED],
                                          starts__lte=ends, ends__gte=starts).exists()
    if overlap:
        raise BusinessError("overlap", "There is already leave on these dates")
    half = (half or "").upper()
    if half in ("AM", "PM"):
        half_day = True
    if half_day:
        if ends != starts:
            raise BusinessError("bad_dates", "A half day is a single date")
        half = half if half in ("AM", "PM") else "AM"
    else:
        half = ""
    days = leave_days(starts, ends, half_day)
    check_balance(staff, leave_type, days, starts)
    req = LeaveRequest.objects.create(staff=staff, leave_type=leave_type, starts=starts, ends=ends, half_day=half_day,
                                      half=half, days=days, reason=reason[:200], document=document)
    mark_roster(req)
    audit.log("leave.record" if on_behalf else "leave.apply", actor=by, outlet=staff.user.outlet_id,
              entity="LeaveRequest", entity_id=req.pk,
              after={"staff": staff.pk, "type": leave_type.code, "starts": starts, "ends": ends, "days": req.days}
              | ({"short_notice": True, "notice_days": leave_type.notice_days} if short_notice else {}))
    if on_behalf:
        notify(staff.user, "leave", f"{by.name} recorded {leave_type.name} for you", f"{starts:%d %b} – {ends:%d %b}")
    return req


@transaction.atomic
def cancel_leave(req, by, reason=""):
    """Staff can withdraw their own pending request; HQ or the outlet manager can cancel pending or approved leave."""
    from people.models import Shift
    req = LeaveRequest.objects.select_for_update().get(pk=req.pk)
    own = by.pk == req.staff.user_id
    if req.status == LeaveRequest.Status.PENDING and own:
        pass
    elif req.status in (LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED) and _can_approve(by, req.staff) and not own:
        pass
    else:
        raise BusinessError("forbidden", "This leave cannot be cancelled by you", 403)
    was = req.status
    req.status, req.decided_by, req.decided_at = LeaveRequest.Status.CANCELLED, by, timezone.now()
    req.save(update_fields=["status", "decided_by", "decided_at"])
    unmark_roster(req)       # the roster days go back to how they were
    if not own:
        notify(req.staff.user, "leave", f"{req.leave_type.name} cancelled", reason or f"{req.starts:%d %b} – {req.ends:%d %b}")
    audit.log("leave.cancel", actor=by, outlet=req.staff.user.outlet_id, entity="LeaveRequest", entity_id=req.pk,
              before={"status": was}, after={"reason": reason})
    return req


def ensure_entitlements(staff, year=None):
    """Give a staff member this year's entitlement for every paid leave type, at the default, if not set yet."""
    year = year or timezone.localdate().year
    have = set(LeaveEntitlement.objects.filter(staff=staff, year=year).values_list("leave_type_id", flat=True))
    for lt in LeaveType.objects.filter(paid=True).exclude(pk__in=have):
        LeaveEntitlement.objects.create(staff=staff, leave_type=lt, year=year, days=lt.default_days)


def leave_balances(staff, year=None):
    """Every leave type for one staff member. Unpaid leave has no limit: entitled/balance are None."""
    year = year or timezone.localdate().year
    taken, pending = {}, {}
    for r in LeaveRequest.objects.filter(staff=staff, starts__year=year,
                                         status__in=[LeaveRequest.Status.APPROVED, LeaveRequest.Status.PENDING]):
        bucket = taken if r.status == LeaveRequest.Status.APPROVED else pending
        bucket[r.leave_type_id] = bucket.get(r.leave_type_id, 0) + r.days
    ents = {e.leave_type_id: e for e in LeaveEntitlement.objects.filter(staff=staff, year=year)}
    out = []
    from workforce.models import leave_type_order
    for lt in LeaveType.objects.order_by(leave_type_order(), "pk"):
        e = ents.get(lt.pk)
        t = taken.get(lt.pk, 0)
        entitled = (e.days + e.carried) if e else (None if not lt.paid else Decimal("0"))
        out.append({"leave_type": lt.pk, "type": lt.name, "code": lt.code, "paid": lt.paid,
                    "entitled": entitled, "days": e.days if e else (None if not lt.paid else Decimal("0")),
                    "carried": e.carried if e else 0, "taken": t, "pending": pending.get(lt.pk, 0),
                    "balance": None if entitled is None else entitled - t})
    return out


def set_entitlements(staff, year, items, by=None):
    """HQ / HR set how many days of each leave type a staff member gets this year (can differ per person)."""
    changes = {}
    for it in items:
        lt = LeaveType.objects.get(pk=it["leave_type"])
        if not lt.paid:
            continue   # unpaid leave has no entitlement
        days = Decimal(str(it["days"]))
        if days < 0 or days > 366:
            raise BusinessError("bad_days", f"{lt.name}: days must be between 0 and 366")
        e = LeaveEntitlement.objects.filter(staff=staff, leave_type=lt, year=year).first()
        old = e.days if e else None
        if old == days:
            continue
        LeaveEntitlement.objects.update_or_create(staff=staff, leave_type=lt, year=year, defaults={"days": days})
        changes[lt.code] = {"from": old, "to": days}
    if changes:
        audit.log("leave.entitlement", actor=by, outlet=staff.user.outlet_id, entity="LeaveEntitlement",
                  entity_id=staff.pk, after={"staff": staff.user.name, "year": year, "changes": changes})
    return changes


def ensure_future_year(staff, year):
    """Leave applied for next year before 1 January: give next year the same allowance as this year now.
    Unused days are added as carry-forward when the year rolls over."""
    if year <= timezone.localdate().year or LeaveEntitlement.objects.filter(staff=staff, year=year).exists():
        return
    for e in LeaveEntitlement.objects.filter(staff=staff, year=year - 1):
        LeaveEntitlement.objects.get_or_create(staff=staff, leave_type_id=e.leave_type_id, year=year,
                                               defaults={"days": e.days})
    ensure_entitlements(staff, year)


def check_balance(staff, leave_type, days, starts):
    if not leave_type.paid:
        return
    ensure_future_year(staff, starts.year)
    b = next(x for x in leave_balances(staff, starts.year) if x["leave_type"] == leave_type.pk)
    available = b["entitled"] - b["taken"] - b["pending"]
    if days > available:
        raise BusinessError("not_enough_leave",
                            f"Only {available:g} day{'s' if available != 1 else ''} of {leave_type.name} left "
                            f"(entitled {b['entitled']:g}, taken {b['taken']:g}, pending {b['pending']:g}). "
                            "Use Unpaid leave for the rest.", extra={"available": str(available)})


def roll_over_entitlements(year=None):
    """1 January: copy each staff member's entitlement to the new year, plus carry-forward of unused days."""
    year = year or timezone.localdate().year
    from people.models import StaffProfile
    n = 0
    for sp in StaffProfile.objects.filter(user__is_active=True):
        last = {e.leave_type_id: e for e in LeaveEntitlement.objects.filter(staff=sp, year=year - 1).select_related("leave_type")}
        bal = {b["leave_type"]: b for b in leave_balances(sp, year - 1)}
        for lt_id, e in last.items():
            left = bal[lt_id]["balance"] or Decimal("0")
            carry = min(max(left, Decimal("0")), e.leave_type.carry_forward_days)
            ent, made = LeaveEntitlement.objects.get_or_create(staff=sp, leave_type_id=lt_id, year=year,
                                                               defaults={"days": e.days, "carried": carry})
            if not made and ent.carried != carry:     # made early (leave applied in advance): add the carry now
                ent.carried = carry
                ent.save(update_fields=["carried"])
            n += made
        ensure_entitlements(sp, year)
    return n


def leave_clashes(staff, starts, ends):
    """Active appointments the staff member is booked to perform on these dates."""
    from django.db.models import Q
    from bookings.models import Appointment
    return list(Appointment.objects.filter(
        Q(performer=staff) | Q(performer__isnull=True, therapist=staff), status__in=Appointment.ACTIVE,
        start__date__gte=starts, start__date__lte=ends).select_related("client__user", "outlet").order_by("start"))


def flag_leave_clashes(req, by):
    """Approved leave over booked appointments: mark them as needing a stand-in and tell the outlet and HQ."""
    from bookings.models import Appointment
    from bookings.services import bump_availability, notify_staff
    from core.models import Role, User
    clashes = leave_clashes(req.staff, req.starts, req.ends)
    if req.half_day:
        return [a.pk for a in clashes]   # half day: we can't tell which half; just report them
    for a in clashes:
        Appointment.objects.filter(pk=a.pk).update(standin_requested=True)
        notify_staff(a, "standin_needed", f"Stand-in needed: {req.staff.user.name} is on leave", exclude=by,
                     extra_users=User.objects.filter(role=Role.HQ_ADMIN, is_active=True))
    transaction.on_commit(bump_availability)
    return [a.pk for a in clashes]


@transaction.atomic
def decide_leave(req, by, approve):
    from people.models import Shift
    if not _can_approve(by, req.staff) or by.pk == req.staff.user_id:
        raise BusinessError("forbidden", "Manager approval required", 403)
    if req.status != LeaveRequest.Status.PENDING:
        raise BusinessError("not_pending", "Already decided")
    req.status = LeaveRequest.Status.APPROVED if approve else LeaveRequest.Status.REJECTED
    req.decided_by, req.decided_at = by, timezone.now()
    req.save()
    affected = []
    if approve:
        mark_roster(req)
    else:
        unmark_roster(req)
    if approve:
        affected = flag_leave_clashes(req, by)
    notify(req.staff.user, "leave", f"Leave {'approved' if approve else 'rejected'}", req.leave_type.name)
    req.affected_appointments = affected
    audit.log("leave." + ("approve" if approve else "reject"), actor=by, outlet=req.staff.user.outlet_id,
              entity="LeaveRequest", entity_id=req.pk,
              after={"staff": req.staff.user.name, "type": req.leave_type.code, "starts": req.starts, "ends": req.ends,
                     "appointments_affected": affected})
    return req
