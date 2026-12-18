"""Roster: add/edit/remove shifts, CSV template per outlet for a week or month, upload with preview; all audited."""
from datetime import date, timedelta

from core.models import AuditLog


def _monday():
    t = date.today() + timedelta(days=14)
    return t - timedelta(days=t.weekday())


def test_template_round_trip_and_audit(db, api, hq, manager):
    from people.models import Shift, StaffProfile
    outlet = manager.outlet
    sp = StaffProfile.objects.filter(user__outlet=outlet, user__is_active=True).exclude(user__staff_code=None).first()
    if sp is None:
        sp = StaffProfile.objects.filter(user__outlet=outlet).first()
        sp.user.staff_code = "RT-01"
        sp.user.save()
    mon = _monday()
    Shift.objects.filter(date__gte=mon, date__lte=mon + timedelta(days=30)).delete()
    r = api(manager).get(f"/api/shifts/template?outlet={outlet.id}&from={mon}&to={mon + timedelta(days=6)}")
    assert r.status_code == 200 and "attachment" in r["Content-Disposition"]
    text = r.content.decode("utf-8-sig")
    lines = text.splitlines()
    assert lines[0].startswith('"# Roster') and lines[1].startswith("Staff code,Staff name,")
    # fill in: first staff row works Mon, off Tue, stand-in Wed, nonsense Thu
    rows = [l for l in lines[2:] if l.startswith(sp.user.staff_code + ",")]
    assert rows
    filled = f"{sp.user.staff_code},{sp.user.name},10:00-19:00,OFF,SI 12:00-21:00,tomorrow,,,"
    csv_text = "\n".join(lines[:2] + [filled])
    import io
    f = io.BytesIO(csv_text.encode())
    f.name = "roster.csv"
    prev = api(manager).post("/api/shifts/upload", {"outlet": outlet.id, "file": f}, format="multipart")
    assert prev.status_code == 200 and prev.data["dry_run"] and prev.data["created"] == 3 and len(prev.data["problems"]) == 1
    assert not Shift.objects.filter(staff=sp, date=mon).exists()          # preview saved nothing
    f.seek(0)
    r = api(manager).post("/api/shifts/upload", {"outlet": outlet.id, "file": f, "dry_run": "0"}, format="multipart")
    assert r.data["created"] == 3
    assert Shift.objects.get(staff=sp, date=mon + timedelta(days=2)).kind == "STAND_IN"
    assert AuditLog.objects.filter(action="roster.set", after__via="roster upload").count() == 3
    assert AuditLog.objects.filter(action="roster.import").exists()
    # change Mon, clear Tue
    f2 = io.BytesIO("\n".join(lines[:2] + [f"{sp.user.staff_code},{sp.user.name},09:00-18:00,CLEAR,,,,,"]).encode())
    f2.name = "r2.csv"
    r = api(manager).post("/api/shifts/upload", {"outlet": outlet.id, "file": f2, "dry_run": "0"}, format="multipart")
    assert r.data["changed"] == 1 and r.data["removed"] == 1
    assert AuditLog.objects.filter(action="roster.change", after__via="roster upload").exists()
    assert AuditLog.objects.filter(action="roster.delete").exists()


def test_month_template_and_permissions(db, api, hq, manager, frontdesk):
    from core.models import Outlet
    mon = _monday()
    other = Outlet.objects.exclude(pk=manager.outlet_id).first()
    assert api(manager).get(f"/api/shifts/template?outlet={other.id}&from={mon}&to={mon + timedelta(days=6)}").status_code == 403
    r = api(hq).get(f"/api/shifts/template?outlet={other.id}&from={mon}&to={mon + timedelta(days=30)}")
    assert r.status_code == 200 and r.content.decode("utf-8-sig").splitlines()[1].count(",") == 32
    assert api(hq).get(f"/api/shifts/template?outlet={other.id}&from={mon}&to={mon + timedelta(days=90)}").status_code == 400
