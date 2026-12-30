"""Leave shows on the roster (full day / AM / PM), admin records leave, reset leave to 0."""
from datetime import time, timedelta

import pytest
from django.utils import timezone

from people.models import Shift
from workforce.models import LeaveEntitlement, LeaveType

pytestmark = pytest.mark.django_db


def test_apply_shows_on_roster_and_reject_restores(api, wendy, manager, jb):
    mc = LeaveType.objects.filter(needs_document=False).first()
    day = timezone.localdate() + timedelta(days=20)
    Shift.objects.update_or_create(staff=wendy.staff_profile, date=day, defaults={"outlet": jb, "kind": "WORK",
                                                                                   "start": time(10), "end": time(19)})
    r = api(wendy).post("/api/leave", {"leave_type": mc.pk, "starts": day.isoformat(), "ends": day.isoformat(), "reason": "fever"},
                        format="json")
    assert r.status_code == 201, r.data
    sh = Shift.objects.get(staff=wendy.staff_profile, date=day)
    assert sh.kind == "LEAVE" and sh.leave_request_id == r.data["id"] and sh.start == time(10)
    row = api(manager).get("/api/shifts", {"outlet": jb.pk, "date": day.isoformat()}).data
    rows = row["results"] if isinstance(row, dict) else row
    mine = next(x for x in rows if x["staff"] == wendy.staff_profile.pk)
    assert mine["leave_code"] == mc.code and mine["leave_status"] == "PENDING"
    assert api(manager).post(f"/api/leave/{r.data['id']}/decide", {"approve": False}, format="json").status_code == 200
    sh.refresh_from_db()
    assert sh.kind == "WORK" and sh.leave_request_id is None


def test_half_day_and_admin_records(api, wendy, manager, jb):
    al = LeaveType.objects.filter(paid=True).first()
    day = timezone.localdate() + timedelta(days=22)
    r = api(manager).post("/api/leave", {"staff": wendy.staff_profile.pk, "leave_type": al.pk, "starts": day.isoformat(),
                                         "ends": day.isoformat(), "half": "PM", "approve": "true"}, format="json")
    assert r.status_code == 201, r.data
    sh = Shift.objects.get(staff=wendy.staff_profile, date=day)
    assert sh.kind == "LEAVE" and sh.half == "PM" and r.data["status"] == "APPROVED"
    # she can still be booked in the morning only
    from bookings.services import staff_window
    from datetime import datetime
    tz = timezone.get_current_timezone()
    w = staff_window(wendy.staff_profile, jb, day, datetime.combine(day, time(9), tzinfo=tz), datetime.combine(day, time(21), tzinfo=tz))
    assert w and w[1].hour == 13


def test_reset_leave(api, owner, wendy, cindy):
    al = LeaveType.objects.filter(paid=True).first()
    y = timezone.localdate().year
    LeaveEntitlement.objects.update_or_create(staff=wendy.staff_profile, leave_type=al, year=y, defaults={"days": 14})
    assert api(owner).post("/api/hr/leave-reset", {"all": True}, format="json").status_code == 400     # needs RESET
    r = api(owner).post("/api/hr/leave-reset", {"all": True, "confirm": "RESET"}, format="json")
    assert r.status_code == 200 and r.data["staff"] >= 2
    assert LeaveEntitlement.objects.get(staff=wendy.staff_profile, leave_type=al, year=y).days == 0
    assert api(cindy).post("/api/hr/leave-reset", {"all": True, "confirm": "RESET"}, format="json").status_code == 403
