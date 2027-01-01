"""Booking rules, Dual Confirmation, PIN and refunds."""
from datetime import timedelta
from decimal import Decimal as D

import pytest

pytestmark = pytest.mark.django_db
from django.utils import timezone

from bookings import services as bk
from bookings.models import Appointment, AppointmentItem, TreatmentConfirmation
from core import pins
from core.crypto import decrypt
from core.errors import BusinessError
from people.models import PackageBalance, SessionLedger
from tests.conftest import at


def _pin(outlet):
    return decrypt(pins.ensure_pin(outlet).pin_encrypted)


def test_client_cannot_book_same_day(tess, jb, cindy, svc):
    now = timezone.localtime()
    if now.hour >= 18:
        pytest.skip("too late in the day for a same-day slot")
    with pytest.raises(BusinessError) as e:
        bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile,
                          start=now + timedelta(hours=1), items=[{"service_id": svc["FC-024"].pk}], by=tess)
    assert e.value.code == "no_same_day"


def _pin_rule(key, on):
    from django.core.cache import cache
    from core.models import SystemSetting
    SystemSetting.objects.update_or_create(key=key, defaults={"value": on})
    cache.delete(f"setting:{key}")


def test_staff_same_day_no_pin_by_default(frontdesk, tess, jb, cindy, svc):
    now = timezone.localtime()
    if now.hour >= 18:
        pytest.skip("too late in the day")
    start = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=start,
                          items=[{"service_id": svc["EY-002"].pk}], by=frontdesk)
    assert a.same_day


def test_staff_same_day_needs_pin_when_switched_on(frontdesk, tess, jb, cindy, svc):
    _pin_rule("PIN_SAME_DAY_BOOKING", True)
    now = timezone.localtime()
    if now.hour >= 18:
        pytest.skip("too late in the day")
    start = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    with pytest.raises(BusinessError) as e:
        bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=start,
                          items=[{"service_id": svc["EY-002"].pk}], by=frontdesk)
    assert e.value.code == "pin_invalid"
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=start,
                          items=[{"service_id": svc["EY-002"].pk}], by=frontdesk, pin=_pin(jb))
    assert a.same_day


def test_staff_booking_awaits_payment_then_reminds_and_releases(frontdesk, tess, jb, cindy, svc):
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(5, 11),
                          items=[{"service_id": svc["FC-024"].pk}], by=frontdesk)
    assert a.status == Appointment.Status.AWAITING_PAYMENT
    assert a.payment_due_at == at(3, 11)  # released 2 days before if unpaid
    Appointment.objects.filter(pk=a.pk).update(start=at(2, 11))
    assert bk.send_payment_reminders() >= 1
    Appointment.objects.filter(pk=a.pk).update(payment_due_at=timezone.now() - timedelta(minutes=1))
    bk.release_unpaid()
    a.refresh_from_db()
    assert a.status == Appointment.Status.RELEASED


def test_package_booking_confirmed_without_payment(tess, jb, cindy, svc):
    bal = PackageBalance.objects.get(client=tess.client, service=svc["SP-001"])
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(3, 15),
                          items=[{"service_id": svc["SP-001"].pk, "package_balance_id": bal.pk}], by=tess)
    assert a.status == Appointment.Status.CONFIRMED and a.amount_due == 0


def test_client_pays_in_app_and_is_confirmed(pay_at_booking, tess, jb, cindy, svc):
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(4, 12),
                          items=[{"service_id": svc["FC-024"].pk}], by=tess)
    a = bk.pay_booking(a, tess, "FPX", "REF1")
    assert a.status == Appointment.Status.CONFIRMED
    inv = a.invoices.get()
    assert inv.status == "PAID" and inv.lines.first().credits.first().staff_id == cindy.staff_profile.pk


def test_double_booking_prevented(pay_at_booking, tess, jb, cindy, svc):
    bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(6, 12),
                      items=[{"service_id": svc["FC-024"].pk}], by=tess)
    with pytest.raises(BusinessError) as e:
        bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(6, 12, 30),
                          items=[{"service_id": svc["EY-002"].pk}], by=tess)
    assert e.value.code == "slot_taken"


# ---------------- Dual confirmation ----------------
def _done_appointment(tess, jb, cindy, svc):
    bal = PackageBalance.objects.get(client=tess.client, service=svc["FC-010"])
    a = Appointment.objects.create(code="DC1", client=tess.client, outlet=jb, therapist=cindy.staff_profile,
                                   start=timezone.now() - timedelta(hours=2), end=timezone.now() - timedelta(minutes=30),
                                   status=Appointment.Status.CHECKED_IN, source="APP")
    AppointmentItem.objects.create(appointment=a, service=svc["FC-010"], package_balance=bal, service_points=D("3"))
    return a, bal


def test_only_assigned_beautician_can_confirm(tess, jb, cindy, wendy, svc):
    a, _ = _done_appointment(tess, jb, cindy, svc)
    with pytest.raises(BusinessError) as e:
        bk.beautician_confirm(a, wendy)
    assert e.value.code == "not_assigned"


def test_dual_confirmation_happy_path(tess, jb, cindy, svc):
    a, bal = _done_appointment(tess, jb, cindy, svc)
    bk.beautician_confirm(a, cindy)
    a.refresh_from_db()
    bal.refresh_from_db()
    assert a.status == Appointment.Status.AWAITING_CLIENT
    assert bal.sessions_left == 6
    assert a.items.first().sp_status == "PENDING"            # no service point yet
    c = a.confirmation
    assert c.summary["items"][0]["sessions_left"] == 6        # what the client sees
    bk.client_confirm(a, tess)
    a.refresh_from_db()
    c.refresh_from_db()
    assert c.status == TreatmentConfirmation.Status.VERIFIED and c.client_confirmed_at and c.beautician_confirmed_at
    assert a.status == Appointment.Status.COMPLETED
    assert a.items.first().sp_status == "ELIGIBLE"
    assert SessionLedger.objects.get(appointment=a).kind == "FINAL"


def test_dispute_flags_and_review_can_reverse(tess, jb, cindy, svc, manager):
    a, bal = _done_appointment(tess, jb, cindy, svc)
    bk.beautician_confirm(a, cindy)
    bk.client_dispute(a, tess, "I had a different treatment")
    a.refresh_from_db()
    assert a.status == Appointment.Status.FLAGGED
    bk.resolve_flag(a, manager, verified=False, note="Checked CCTV/notes: not performed")
    a.refresh_from_db()
    bal.refresh_from_db()
    assert bal.sessions_left == 7                              # session returned
    assert a.items.first().sp_status == "REJECTED"             # no service point claim


def test_no_response_is_flagged(tess, jb, cindy, svc):
    a, _ = _done_appointment(tess, jb, cindy, svc)
    bk.beautician_confirm(a, cindy)
    TreatmentConfirmation.objects.filter(appointment=a).update(client_deadline=timezone.now() - timedelta(minutes=1))
    assert bk.flag_unconfirmed() == 1
    a.refresh_from_db()
    assert a.status == Appointment.Status.FLAGGED and a.confirmation.status == "NO_RESPONSE"


# ---------------- PIN ----------------
def test_manager_needs_pin_hq_does_not(manager, hq, tess, jb, cindy, svc):
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(7, 11),
                          items=[{"service_id": svc["EY-002"].pk}], by=manager)
    with pytest.raises(BusinessError) as e:
        bk.cancel_booking(a, manager, "Client asked")
    assert e.value.code == "pin_invalid"
    bk.cancel_booking(a, hq, "Client asked")  # HQ holds the PIN — direct


def test_pin_lockout_after_three_wrong(manager, jb):
    for _ in range(3):
        with pytest.raises(BusinessError):
            pins.verify(jb.pk, "0000" if _pin(jb) != "0000" else "1111", manager, "test")
    with pytest.raises(BusinessError) as e:
        pins.verify(jb.pk, _pin(jb), manager, "test")
    assert e.value.code == "pin_locked"


def test_outlet_manager_cannot_see_pins_but_can_request(api, manager, hq):
    assert api(manager).get("/api/pins/today").status_code == 403
    r = api(manager).post("/api/pin-requests", {"reason": "Same-day walk-in"}, format="json")
    assert r.status_code == 201
    r2 = api(hq).post(f"/api/pin-requests/{r.json()['id']}/decide", {"approve": True}, format="json")
    assert r2.status_code == 200
    note = manager.notifications.filter(kind="pin_sent").first()
    assert note and _pin(manager.outlet) in note.body


def test_partial_refund_with_pin(pay_at_booking, tess, jb, cindy, svc, manager, frontdesk):
    from sales import services as sales
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(8, 12),
                          items=[{"service_id": svc["FC-024"].pk}], by=tess)
    a = bk.pay_booking(a, tess)
    inv = a.invoices.get()
    with pytest.raises(BusinessError):
        sales.refund(inv, frontdesk, lines=[{"line_id": inv.lines.first().pk, "amount": "80"}], method="WALLET",
                     reason="Goodwill")
    wallet = tess.client.wallet_balance
    rf = sales.refund(inv, frontdesk, lines=[{"line_id": inv.lines.first().pk, "amount": "80"}], method="WALLET",
                      reason="Goodwill", pin=_pin(jb))
    tess.client.refresh_from_db()
    assert rf.authorisation == "pin" and not rf.is_full and tess.client.wallet_balance == wallet + D("80")


def test_audit_chain_and_append_only(hq):
    from core.audit import log, verify_chain
    from core.models import AuditLog
    e = log("test.event", actor=hq)
    ok, bad = verify_chain()
    assert ok, bad
    with pytest.raises(Exception):
        AuditLog.objects.filter(pk=e.pk).update(action="tampered")


def test_availability_cache_drops_a_slot_once_booked(pay_at_booking, tess, jb, cindy, svc, settings):
    from django.db import transaction
    day = at(9, 12).date()
    s = svc["EY-002"]
    first = bk.availability(jb, s, day, cindy.staff_profile)
    slot = next(x for x in first if x["time"] == "12:00")
    with transaction.atomic():
        bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(9, 12),
                          items=[{"service_id": s.pk}], by=tess)
    bk.bump_availability()  # on_commit does this in production; the test transaction never commits
    again = [x["time"] for x in bk.availability(jb, s, day, cindy.staff_profile)]
    assert slot["time"] not in again


def test_change_beautician_no_pin_but_moving_still_needs_it(api, frontdesk, hq, tess, jb, cindy, wendy, svc):
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(3, 11),
                          items=[{"service_id": svc["FC-024"].pk}], by=frontdesk)
    # same time, another beautician: no PIN
    a = bk.reschedule(a, frontdesk, a.start, therapist=wendy.staff_profile)
    assert a.therapist_id == wendy.staff_profile.pk
    # moving the time still needs the PIN (unless HQ switches that off too)
    with pytest.raises(BusinessError) as e:
        bk.reschedule(a, frontdesk, at(3, 15))
    assert e.value.code == "pin_invalid"
    _pin_rule("PIN_CANCEL_OR_MOVE", False)
    assert bk.reschedule(a, frontdesk, at(3, 15)).start == at(3, 15)
    # HQ sets the rules in Settings; outlet staff can't
    assert api(frontdesk).put("/api/settings/pin-rules", {"change_beautician": True}, format="json").status_code == 403
    r = api(hq).put("/api/settings/pin-rules", {"change_beautician": True, "cancel_or_move": True}, format="json")
    assert r.status_code == 200 and r.data == {"same_day_booking": False, "change_beautician": True, "cancel_or_move": True}
    with pytest.raises(BusinessError):
        bk.reschedule(a, frontdesk, a.start, therapist=cindy.staff_profile)


def test_missing_pin_is_not_a_wrong_attempt(db, jb, manager):
    from django.core.cache import cache
    from core import pins
    from core.errors import BusinessError
    for _ in range(8):
        with pytest.raises(BusinessError) as e:
            pins.verify(jb.pk, "", manager, "test")
        assert e.value.extra.get("pin_required")
    assert cache.get(f"pinlock:{manager.pk}:{jb.pk}", 0) == 0


def test_staff_cancel_after_check_in_notifies_client(api, hq, tess, cindy, jb, svc):
    from datetime import timedelta
    from django.utils import timezone
    from bookings.models import Appointment
    from core.models import Notification
    start = timezone.localtime().replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    a = Appointment.objects.create(code="ACXL0001", client=tess.client, outlet=jb, therapist=cindy.staff_profile,
                                   start=start, end=start + timedelta(hours=2), status="CHECKED_IN")
    assert api(hq).post(f"/api/appointments/{a.pk}/cancel", {"reason": ""}, format="json").status_code == 400
    r = api(hq).post(f"/api/appointments/{a.pk}/cancel", {"reason": "Client had to leave"}, format="json")
    assert r.status_code == 200 and r.data["status"] == "CANCELLED", r.data
    n = Notification.objects.filter(user=tess, kind="booking_cancelled").latest("id")
    assert "Client had to leave" in n.body and jb.name in n.body
    # the client sees it cancelled in her app
    mine = api(tess).get(f"/api/appointments/{a.pk}").data
    assert mine["status"] == "CANCELLED"
