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


def test_whos_in_visible_to_staff(api, cindy, wendy, jb):
    _ev(cindy.staff_profile, jb, "IN", timezone.localdate(), 0, 1)
    r = api(wendy).get("/api/attendance/whos-in").data
    row = next(x for x in r["rows"] if x["staff"] == cindy.staff_profile.pk)
    assert row["state"] == "IN" and r["in"] >= 1


def test_first_phone_registered_and_no_selfie_needed(api, cindy, jb):
    from workforce.services import kiosk_token
    from core.models import Outlet
    Outlet.objects.filter(pk=jb.pk).update(latitude=None, longitude=None, network_ips=[])
    from workforce.models import Device
    Device.objects.filter(user=cindy).delete()
    c = api(cindy)
    r = c.post("/api/attendance/clock", {"qr": kiosk_token(jb.pk)}, format="multipart", HTTP_X_DEVICE_ID="phone-1")
    assert r.status_code == 200, {k: v for k, v in r.data["checks"].items() if not v["ok"]}
    assert r.data["result"] == "ACCEPTED" and r.data["kind"] == "IN"
    # a different phone later needs approval
    r = c.post("/api/attendance/clock", {"qr": kiosk_token(jb.pk)}, format="multipart", HTTP_X_DEVICE_ID="phone-2")
    assert r.data["result"] == "BLOCKED" and not r.data["checks"]["device"]["ok"]


def test_worked_on_day_off(api, manager, hq, cindy, jb):
    """Rostered OFF but she clocked in: flagged 'Worked on day off' on the attendance page and report."""
    from people.models import Shift
    sp = cindy.staff_profile
    day = timezone.localdate() - timedelta(days=2)
    Shift.objects.update_or_create(staff=sp, date=day, defaults=dict(outlet=jb, kind="OFF", start=None, end=None, published=True))
    _ev(sp, jb, "IN", day, 11, 0)
    _ev(sp, jb, "OUT", day, 17, 0)
    row = next(x for x in api(manager).get("/api/attendance/day", {"date": day.isoformat()}).data["rows"] if x["staff"] == sp.pk)
    assert row["worked_off"] and "Worked on day off" in row["flags"] and row["late_min"] == 0
    r = api(hq).get("/api/reports/attendance", {"from": day.isoformat(), "to": day.isoformat()})
    assert r.status_code == 200
    rows = r.data["rows"] if isinstance(r.data, dict) and "rows" in r.data else r.data
    assert any(x.get("status") == "Worked on day off" for x in rows), rows


def test_failed_try_from_another_browser_doesnt_lock_her_out(api, cindy, jb):
    """iPhone: tried in Safari (blocked, e.g. expired QR), then from the home-screen app (separate storage). Until she
    has clocked in successfully once, the phone she uses is registered; afterwards a new one needs approval."""
    from workforce.services import kiosk_token
    from core.models import Outlet
    from workforce.models import Device
    Outlet.objects.filter(pk=jb.pk).update(latitude=None, longitude=None, network_ips=[])
    Device.objects.filter(user=cindy).delete()
    ClockEvent.objects.filter(staff=cindy.staff_profile).delete()
    c = api(cindy)
    r = c.post("/api/attendance/clock", {"qr": f"{jb.pk}.0.expired"}, format="multipart", HTTP_X_DEVICE_ID="safari")
    assert r.data["result"] == "BLOCKED" and r.data["checks"]["device"]["ok"]
    # her code shows in the home-screen app too, before any successful clock-in
    assert c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="home-app").status_code == 200
    r = c.post("/api/attendance/clock", {"qr": kiosk_token(jb.pk)}, format="multipart", HTTP_X_DEVICE_ID="home-app")
    assert r.data["result"] == "ACCEPTED", r.data["checks"]
    r = c.post("/api/attendance/clock", {"qr": kiosk_token(jb.pk)}, format="multipart", HTTP_X_DEVICE_ID="another")
    assert r.data["result"] == "BLOCKED" and not r.data["checks"]["device"]["ok"]
    assert c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="another2").status_code == 403
