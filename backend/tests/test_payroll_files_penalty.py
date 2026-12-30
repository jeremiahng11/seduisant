"""Lateness penalty on the payslip, and the EPF / PERKESO / LHDN upload files."""
from datetime import date, datetime, time
from decimal import Decimal as D

import pytest
from django.core.cache import cache
from django.utils import timezone

from compensation.models import Payslip, SalaryProfile
from workforce.models import ClockEvent

pytestmark = pytest.mark.django_db
Y, M = 2026, 11


def _salary(sp, **kw):
    return SalaryProfile.objects.update_or_create(staff=sp, defaults=dict(
        basic_salary=D("2600"), fixed_allowance=D("0"), effective_from=date(2026, 1, 1), epf_no="13635178",
        socso_no="", tax_no="IG 531367080", date_of_birth=date(1995, 5, 5), **kw))[0]


def _late(sp, outlet, day, h, m):
    from people.models import Shift
    Shift.objects.update_or_create(staff=sp, date=day, defaults=dict(outlet=outlet, kind="WORK", start=time(10), end=time(19),
                                                                     published=True))
    tz = timezone.get_current_timezone()
    ClockEvent.objects.create(staff=sp, outlet=outlet, kind="IN", result="ACCEPTED", at=datetime.combine(day, time(h, m), tz))
    ClockEvent.objects.create(staff=sp, outlet=outlet, kind="OUT", result="ACCEPTED", at=datetime.combine(day, time(19, 0), tz))


def _line(slip, start):
    return next((x for x in slip.lines if x["label"].startswith(start)), None)


def test_penalty_modes(api, owner, hq, cindy, jb):
    sp = cindy.staff_profile
    _salary(sp)
    _late(sp, jb, date(Y, M, 3), 10, 35)          # 35 min late
    _late(sp, jb, date(Y, M, 4), 11, 0)           # 60 min late, excused below
    _late(sp, jb, date(Y, M, 5), 10, 2)           # within the 5-minute grace
    api(owner).post("/api/attendance/remark", {"staff": sp.pk, "date": f"{Y}-{M}-04", "remark": "Traffic accident, agreed",
                                               "excuse_late": True}, format="json")
    c = api(owner)
    # default: count only
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    p = Payslip.objects.get(staff=sp, year=Y, month=M)
    assert p.gross == D("2600.00") and p.statutory["late_days"] == 1 and p.statutory["late_min"] == 35
    assert any("Attendance: 1 late" in n for n in p.statutory["notes"])
    # HQ (no payroll) can't change the penalty
    assert api(hq).put("/api/hr/attendance-rules", {"penalty_mode": "DEDUCT"}, format="json").status_code == 403
    # deduct the time missed: 2600 / 26 / 8 / 60 × 35 min = 7.29
    r = c.put("/api/hr/attendance-rules", {"penalty_mode": "DEDUCT"}, format="json")
    assert r.status_code == 200 and r.data["penalty"]["mode"] == "DEDUCT"
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    p = Payslip.objects.get(staff=sp, year=Y, month=M)
    assert D(_line(p, "Lateness")["amount"]) == D("-7.29") and p.gross == D("2592.71")
    assert D(p.statutory["epf_wages"]) == D("2592.71")
    # fixed amount per late day
    c.put("/api/hr/attendance-rules", {"penalty_mode": "FIXED", "fixed_amount": "10"}, format="json")
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    p = Payslip.objects.get(staff=sp, year=Y, month=M)
    assert D(_line(p, "Lateness")["amount"]) == D("-10.00")
    # attendance allowance: paid with fewer than 2 lates, not with 2
    c.put("/api/hr/attendance-rules", {"penalty_mode": "ALLOWANCE", "allowance_amount": "100", "allowance_max_lates": 2}, format="json")
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    p = Payslip.objects.get(staff=sp, year=Y, month=M)
    assert D(_line(p, "Attendance allowance")["amount"]) == D("100.00") and p.gross == D("2700.00")
    _late(sp, jb, date(Y, M, 6), 10, 30)
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    p = Payslip.objects.get(staff=sp, year=Y, month=M)
    assert "not paid" in _line(p, "Attendance allowance")["label"] and p.gross == D("2600.00")
    cache.clear()


def _company(c):
    return c.put("/api/payroll/employer", {"name": "Seduisant Sdn Bhd", "registration_no": "202301012345", "epf_no": "25503850424",
                                           "socso_code": "A3600-00417K", "tax_e_no": "E 908915-10", "contact_name": "Ahmad bin Ali",
                                           "contact_phone": "011-5189 3646"}, format="json")


def test_statutory_files(api, owner, hr, cindy, wendy):
    c = api(owner)
    SalaryProfile.objects.exclude(staff__in=[cindy.staff_profile, wendy.staff_profile]).delete()   # just these two
    sal = _salary(cindy.staff_profile, pcb_monthly=D("90"))
    _salary(wendy.staff_profile)
    # the MyKad number is stored encrypted and only the last 4 digits are shown
    r = c.patch(f"/api/payroll/salaries/{sal.pk}", {"id_type": "NRIC", "id_number": "900615-10-5521"}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["id_number_last4"] == "•••• 5521" and "id_number" not in r.data and "id_number_enc" not in r.data
    assert "900615105521" not in SalaryProfile.objects.get(pk=sal.pk).id_number_enc
    assert c.patch(f"/api/payroll/salaries/{sal.pk}", {"id_number": "1234"}, format="json").status_code == 400
    c.post("/api/payroll/run", {"year": Y, "month": M}, format="json")
    assert c.get("/api/payroll/files/epf", {"year": Y, "month": M}).data["code"] == "not_published"
    c.post("/api/payroll/publish", {"year": Y, "month": M}, format="json")
    # nothing set up yet → a list of what's missing
    ready = c.get("/api/payroll/files", {"year": Y, "month": M}).data
    assert not ready["epf"]["ok"] and any("EPF employer number" in x for x in ready["epf"]["problems"])
    assert any("MyKad" in x for x in ready["perkeso"]["problems"])          # Wendy has no MyKad yet
    w = SalaryProfile.objects.get(staff=wendy.staff_profile)
    c.patch(f"/api/payroll/salaries/{w.pk}", {"id_type": "PASSPORT", "id_number": "A1234567", "id_country": "id", "socso_no": "SF1234567890"}, format="json")
    assert _company(c).status_code == 200
    ready = c.get("/api/payroll/files", {"year": Y, "month": M}).data
    assert ready["epf"]["ok"] and ready["perkeso"]["ok"] and ready["pcb"]["ok"], ready

    epf = c.get("/api/payroll/files/epf", {"year": Y, "month": M})
    assert epf.status_code == 200 and 'filename="EPFORMA_122026.txt"' in epf["Content-Disposition"]
    lines = epf.content.decode().split("\r\n")
    assert lines[0][:17] == "0EPF MTHLY FORM A" and lines[0][17:57].strip() == "AHMAD BIN ALI" and lines[0][57:77] == "00000000001151893646"
    assert lines[1][:20] == "1" + "25503850424".rjust(19, "0") and lines[1][20:24] == "1226"       # contribution month Dec 2026
    cindy_line = next(x for x in lines if x.startswith("2") and cindy.name.upper()[:10] in x)
    assert cindy_line[1:9] == "13635178" and cindy_line[10:22] == "900615105521"
    assert cindy_line[59:72] == "0000000000338" and cindy_line[72:85] == "0000000000286"           # 13% / 11% of 2600
    assert cindy_line[95:108] == "0000000002600"
    assert lines[-2].startswith("3") and lines[-2][14:19] == "00002"

    per = c.get("/api/payroll/files/perkeso", {"year": Y, "month": M}).content.decode().split("\r\n")
    row = next(x for x in per if "900615105521" in x)
    assert len(row) == 278 and row[:12] == "A360000417K " and row[194:200] == f"{M:02d}{Y}"
    assert row[200:214] == "260000".rjust(14)

    pcb = c.get("/api/payroll/files/pcb", {"year": Y, "month": M})
    assert 'filename="0090891510' in pcb["Content-Disposition"]
    rows = pcb.content.decode().split("\r\n")
    assert rows[0][:27] == "H00908915100090891510" + f"{Y}{M:02d}" and rows[0][27:37] == "0000009000"
    assert rows[1][:12] == "D00531367080" and "900615105521" in rows[1] and rows[1].count("D") >= 1
    assert len(rows) == 3                                     # header, Cindy, trailing newline — Wendy has no PCB
    # payroll managers only; every download is logged
    assert api(hr).get("/api/payroll/files/epf", {"year": Y, "month": M}).status_code == 403
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="payroll.statutory_file").count() == 3
