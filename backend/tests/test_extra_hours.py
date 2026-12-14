"""Extra Working Hours & Time-Off Credit policy."""
from datetime import time, timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from core.errors import BusinessError
from tests.conftest import at
from workforce import services as wf
from workforce.models import ClockEvent, ExtraHoursClaim


@pytest.mark.parametrize("minutes,hours", [(0, "0"), (29, "0"), (30, "0.5"), (59, "0.5"), (60, "1"), (95, "1.5"),
                                           (120, "2")])
@pytest.mark.django_db
def test_credit_conversion(minutes, hours):
    assert wf.credit_hours_for(minutes) == D(hours)


def _appt(staff_user, client_user, outlet, start, minutes, status="COMPLETED"):
    from bookings.models import Appointment
    return Appointment.objects.create(code=f"T{start:%d%H%M}{minutes}", client=client_user.client, outlet=outlet,
                                      therapist=staff_user.staff_profile, start=start,
                                      end=start + timedelta(minutes=minutes), status=status, source="STAFF")


def _clock(staff_user, outlet, cin, cout):
    sp = staff_user.staff_profile
    ClockEvent.objects.create(staff=sp, outlet=outlet, kind="IN", at=cin, result="ACCEPTED")
    ClockEvent.objects.create(staff=sp, outlet=outlet, kind="OUT", at=cout, result="ACCEPTED")


@pytest.mark.django_db
def test_overrun_appointment_earns_one_hour_and_needs_approval(cindy, tess, jb, manager):
    # Shift 10:00–19:00 (seeded). Appointment 18:15–19:45, clocked out 20:05 -> 45 min overrun + 15 min buffer = 1 h.
    a = _appt(cindy, tess, jb, at(-1, 18, 15), 90)
    _clock(cindy, jb, at(-1, 9, 55), at(-1, 20, 5))
    claim = wf.submit_claim(cindy.staff_profile, a)
    assert claim.status == ExtraHoursClaim.Status.PENDING
    assert claim.extra_minutes == 60 and claim.credit_hours == D("1")
    assert wf.credit_balance(cindy.staff_profile) == 0  # nothing until a manager approves
    wf.decide_claim(claim, manager, approve=True)
    assert wf.credit_balance(cindy.staff_profile) == D("1")


@pytest.mark.django_db
def test_under_30_minutes_not_eligible(cindy, tess, jb):
    a = _appt(cindy, tess, jb, at(-1, 18, 0), 70)  # ends 19:10 (+15 buffer = 19:25)
    _clock(cindy, jb, at(-1, 10), at(-1, 19, 20))   # proven 20 min
    c = wf.submit_claim(cindy.staff_profile, a)
    assert c.status == ExtraHoursClaim.Status.INELIGIBLE and "30" in c.reason


@pytest.mark.django_db
def test_no_additional_work_not_eligible(cindy, tess, jb):
    a = _appt(cindy, tess, jb, at(-1, 14), 60)
    _clock(cindy, jb, at(-1, 10), at(-1, 20, 30))  # stayed late, but the appointment was inside the shift
    c = wf.submit_claim(cindy.staff_profile, a)
    assert c.status == ExtraHoursClaim.Status.INELIGIBLE


@pytest.mark.django_db
def test_must_have_clock_records(cindy, tess, jb):
    c = wf.submit_claim(cindy.staff_profile, _appt(cindy, tess, jb, at(-2, 18, 30), 90))
    assert c.status == ExtraHoursClaim.Status.INELIGIBLE and "clock" in c.reason.lower()


@pytest.mark.django_db
def test_cancelled_appointment_needs_verification(cindy, tess, jb, manager):
    a = _appt(cindy, tess, jb, at(-1, 18, 30), 90, status="CANCELLED")
    c = wf.submit_claim(cindy.staff_profile, a)
    assert c.status == ExtraHoursClaim.Status.NEEDS_VERIFICATION
    with pytest.raises(BusinessError):
        wf.decide_claim(c, manager, approve=True)  # manager must enter verified minutes
    wf.decide_claim(c, manager, approve=True, verified_minutes=45)
    c.refresh_from_db()
    assert c.credit_hours == D("0.5")  # 45 verified minutes -> 0.5 h


@pytest.mark.django_db
def test_cannot_claim_someone_elses_appointment(cindy, wendy, tess, jb):
    c = wf.submit_claim(wendy.staff_profile, _appt(cindy, tess, jb, at(-1, 18, 30), 90))
    assert c.status == ExtraHoursClaim.Status.INELIGIBLE


@pytest.mark.django_db
def test_no_self_approval(manager, tess, jb, hq):
    a = _appt(manager, tess, jb, at(-1, 18, 30), 90)
    _clock(manager, jb, at(-1, 10), at(-1, 20, 15))
    c = wf.submit_claim(manager.staff_profile, a)
    with pytest.raises(BusinessError):
        wf.decide_claim(c, manager, approve=True)
    wf.decide_claim(c, hq, approve=True)


@pytest.mark.django_db
def test_time_off_use_and_balance(cindy, tess, jb, manager):
    from workforce.models import TimeCreditEntry
    TimeCreditEntry.objects.create(staff=cindy.staff_profile, kind="EARNED", hours=D("2"))
    use = wf.request_time_off(cindy.staff_profile, "EARLY_DEPARTURE", timezone.localdate(), "1.5")
    with pytest.raises(BusinessError):
        wf.request_time_off(cindy.staff_profile, "LATE_ARRIVAL", timezone.localdate(), "1")  # only 0.5 left uncommitted
    wf.decide_time_off(use, manager, approve=True)
    assert wf.credit_balance(cindy.staff_profile) == D("0.5")


@pytest.mark.django_db
def test_conversion_permission_per_employee(cindy, wendy, hr):
    from workforce.models import TimeCreditEntry
    for u in (cindy, wendy):
        TimeCreditEntry.objects.create(staff=u.staff_profile, kind="EARNED", hours=D("4"))
    # Wendy: time-off only (seeded) -> refused
    with pytest.raises(BusinessError):
        wf.convert_to_pay(wendy.staff_profile, 2, hr, 2026, 12)
    # Cindy: time-off or pay (seeded, RM15/h)
    item = wf.convert_to_pay(cindy.staff_profile, 2, hr, 2026, 12)
    assert item.amount == D("30.00")
    assert wf.credit_balance(cindy.staff_profile) == D("2")


@pytest.mark.django_db
def test_employee_never_sees_conversion_setting(api, cindy, hr):
    r = api(cindy).get("/api/extra-hours/balance")
    assert r.status_code == 200 and "mode" not in r.json() and "permission" not in str(r.json()).lower()
    assert api(cindy).get("/api/hr/extra-hours-permissions").status_code == 403
    assert api(hr).get("/api/hr/extra-hours-permissions").status_code == 200
