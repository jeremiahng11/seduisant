"""Leave shows on the roster (full day / AM / PM), admin records leave, reset leave to 0."""
from datetime import time, timedelta

import pytest
from django.utils import timezone

from people.models import Shift
from workforce.models import LeaveEntitlement, LeaveType

pytestmark = pytest.mark.django_db


def test_apply_shows_on_roster_and_reject_restores(api, wendy, manager, jb):
    mc = LeaveType.objects.filter(needs_document=False).first()
    day = timezone.localdate() + timedelta(days=30)      # beyond the 3-week notice for annual leave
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


def test_annual_leave_needs_three_weeks_notice(api, wendy, manager, hq):
    from core.models import AuditLog
    al, mc = LeaveType.objects.get(code="AL"), LeaveType.objects.get(code="MC")
    assert al.notice_days == 21 and mc.notice_days == 0
    soon = timezone.localdate() + timedelta(days=20)
    ok = timezone.localdate() + timedelta(days=21)
    r = api(wendy).post("/api/leave", {"leave_type": al.pk, "starts": soon.isoformat(), "ends": soon.isoformat()}, format="json")
    assert r.status_code == 400 and r.data["code"] == "short_notice" and r.data["earliest"] == ok.isoformat()
    assert "3 weeks" in r.data["detail"]
    r = api(wendy).post("/api/leave", {"leave_type": al.pk, "starts": ok.isoformat(), "ends": ok.isoformat()}, format="json")
    assert r.status_code == 201, r.data
    # MC: any time (document needed) — not blocked by notice
    r = api(wendy).post("/api/leave", {"leave_type": mc.pk, "starts": timezone.localdate().isoformat(),
                                       "ends": timezone.localdate().isoformat()}, format="json")
    assert r.data.get("code") != "short_notice"
    # the manager may still record short-notice annual leave; it's noted in the audit log
    r = api(manager).post("/api/leave", {"staff": wendy.staff_profile.pk, "leave_type": al.pk, "starts": soon.isoformat(),
                                         "ends": soon.isoformat()}, format="json")
    assert r.status_code == 201, r.data
    assert AuditLog.objects.filter(action="leave.record", entity_id=str(r.data["id"]), after__short_notice=True).exists()
    # HR changes the notice in settings; staff can't
    assert api(wendy).patch(f"/api/leave-types/{al.pk}", {"notice_days": 0}, format="json").status_code == 403
    r = api(hq).patch(f"/api/leave-types/{al.pk}", {"notice_days": 14}, format="json")
    assert r.status_code == 200 and r.data["notice_days"] == 14
    assert AuditLog.objects.filter(action="leave_type.update", entity_id=str(al.pk)).exists()
