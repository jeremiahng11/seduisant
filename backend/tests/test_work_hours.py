"""Each staff member's own working hours: set, template + upload, and filling the roster from them."""
from datetime import date, timedelta

import pytest

from people.models import Shift

pytestmark = pytest.mark.django_db


def test_set_hours_and_fill_roster(api, hq, cindy, jb):
    sp = cindy.staff_profile
    hours = {"mon": "9:30-18:30", "tue": "10:00-19:00", "wed": "OFF", "thu": "11:00-20:00", "fri": "10:00-19:00",
             "sat": "10:00-19:00", "sun": "OFF"}
    r = api(hq).put("/api/shifts/work-hours", {"outlet": jb.pk, "staff": [{"id": sp.pk, "hours": hours}]}, format="json")
    assert r.status_code == 200, r.data
    sp.refresh_from_db()
    assert sp.work_hours["mon"] == "09:30-18:30" and sp.work_hours["wed"] == "OFF"
    bad = api(hq).put("/api/shifts/work-hours", {"outlet": jb.pk, "staff": [{"id": sp.pk, "hours": {"mon": "19:00-10:00"}}]},
                      format="json")
    assert bad.status_code == 400
    # fill two weeks ahead; an existing shift is kept
    mon = date.today() + timedelta(days=7 - date.today().weekday() + 140)
    Shift.objects.filter(staff=sp, date__gte=mon, date__lte=mon + timedelta(days=6)).delete()
    Shift.objects.create(staff=sp, outlet=jb, date=mon, start="12:00", end="21:00", published=True)
    r = api(hq).post("/api/shifts/fill-from-hours", {"outlet": jb.pk, "from": mon.isoformat(),
                                                    "to": (mon + timedelta(days=6)).isoformat()}, format="json")
    assert r.status_code == 200 and r.data["kept"] == 1, r.data
    assert str(Shift.objects.get(staff=sp, date=mon).start) == "12:00:00"
    thu = Shift.objects.get(staff=sp, date=mon + timedelta(days=3))
    assert (thu.kind, str(thu.start), str(thu.end)) == ("WORK", "11:00:00", "20:00:00")
    assert Shift.objects.get(staff=sp, date=mon + timedelta(days=2)).kind == "OFF"


def test_template_and_upload(api, hq, cindy, jb):
    from django.core.files.uploadedfile import SimpleUploadedFile
    r = api(hq).get(f"/api/shifts/work-hours-template?outlet={jb.pk}")
    assert r.status_code == 200
    text = r.content.decode("utf-8-sig")
    assert "Staff code,Staff name,Monday" in text and cindy.name in text
    lines = [l for l in text.splitlines() if l and not l.startswith('"#') and not l.startswith("#")]
    out = [lines[0]]
    for l in lines[1:]:
        cells = l.split(",")[:2]
        out.append(",".join(cells + (["10:00-19:00"] * 5 + ["OFF", "OFF"] if cindy.name in l else [""] * 7)))
    f = lambda: SimpleUploadedFile("hours.csv", "\n".join(out).encode())  # noqa: E731
    r = api(hq).post("/api/shifts/work-hours-upload", {"outlet": jb.pk, "file": f()}, format="multipart")
    assert r.status_code == 200 and r.data["dry_run"] and r.data["changed"] >= 1, r.data
    cindy.staff_profile.refresh_from_db()
    assert not cindy.staff_profile.work_hours                                   # check only
    r = api(hq).post("/api/shifts/work-hours-upload", {"outlet": jb.pk, "file": f(), "dry_run": "0"}, format="multipart")
    cindy.staff_profile.refresh_from_db()
    assert cindy.staff_profile.work_hours["fri"] == "10:00-19:00" and cindy.staff_profile.work_hours["sat"] == "OFF"
