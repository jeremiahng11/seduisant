"""Late clock-in / leaving early against the shift, excused by leave or a manager's remark; scan again to clock out."""
from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from workforce.models import ClockEvent

pytestmark = pytest.mark.django_db


def _ev(staff, outlet, kind, day, h, m):
    return ClockEvent.objects.create(staff=staff, outlet=outlet, kind=kind, result="ACCEPTED",
                                     at=timezone.make_aware(datetime.combine(day, time(h, m))))


def test_late_and_early_with_remark(api, manager, hq, cindy, jb):
    from people.models import Shift
    sp = cindy.staff_profile
    day = timezone.localdate() - timedelta(days=1)
    Shift.objects.update_or_create(staff=sp, date=day, defaults=dict(outlet=jb, kind="WORK", start=time(10, 0), end=time(19, 0), published=True))
    _ev(sp, jb, "IN", day, 10, 20)
    _ev(sp, jb, "OUT", day, 13, 0)           # accidental clock out…
    _ev(sp, jb, "IN", day, 13, 2)            # …clocked in again
    _ev(sp, jb, "OUT", day, 18, 30)
    r = api(manager).get("/api/attendance/day", {"date": day.isoformat()}).data
    row = next(x for x in r["rows"] if x["staff"] == sp.pk)
    assert (row["first_in"], row["last_out"], row["late_min"], row["early_min"]) == ("10:20", "18:30", 20, 30)
    assert row["flags"] == ["Late", "Left early"]
    # the grace period is set by HR / HQ
    assert api(manager).put("/api/hr/attendance-rules", {"late_grace": 30}, format="json").status_code == 403
    assert api(hq).put("/api/hr/attendance-rules", {"late_grace": 30}, format="json").data["late_grace"] == 30
    row = next(x for x in api(manager).get("/api/attendance/day", {"date": day.isoformat()}).data["rows"] if x["staff"] == sp.pk)
    assert row["late_min"] == 0
    api(hq).put("/api/hr/attendance-rules", {"late_grace": 5}, format="json")
    # the manager notes why she left early: excused
    r = api(manager).post("/api/attendance/remark", {"staff": sp.pk, "date": day.isoformat(), "remark": "Clinic appointment, agreed",
                                                     "excuse_early": True}, format="json")
    assert r.status_code == 200, r.data
    row = next(x for x in api(manager).get("/api/attendance/day", {"date": day.isoformat()}).data["rows"] if x["staff"] == sp.pk)
    assert row["flags"] == ["Late", "Left early (excused)"] and row["remark"]["text"].startswith("Clinic")


def test_scan_toggles_in_out_in(api, manager, cindy, jb):
    from workforce.services import next_kind
    sp = cindy.staff_profile
    today = timezone.localdate()
    assert next_kind(sp) == "IN"
    _ev(sp, jb, "IN", today, 0, 1)
    assert next_kind(sp) == "OUT"
    _ev(sp, jb, "OUT", today, 0, 2)
    assert next_kind(sp) == "IN"          # an accidental clock-out: the next scan clocks her in again


def test_my_attendance(api, cindy, jb):
    sp = cindy.staff_profile
    today = timezone.localdate()
    _ev(sp, jb, "IN", today - timedelta(days=1), 10, 2)
    _ev(sp, jb, "OUT", today - timedelta(days=1), 19, 1)
    _ev(sp, jb, "IN", today, 0, 1)
    r = api(cindy).get("/api/attendance/mine").data
    assert r["in_now"] is True and r["next"] == "OUT" and r["today"][0]["kind"] == "IN"
    y = next(h for h in r["history"] if h["date"] == (today - timedelta(days=1)).isoformat())
    assert (y["first_in"], y["last_out"], y["hours"]) == ("10:02", "19:01", 8.98)
