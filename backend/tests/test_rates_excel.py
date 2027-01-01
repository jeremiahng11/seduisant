import io
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook

pytestmark = pytest.mark.django_db


def _wb(api, who):
    r = api(who).get("/api/commission/rates-template", {"year": 2027, "month": 1})
    assert r.status_code == 200
    return load_workbook(io.BytesIO(r.content))


def _up(api, who, wb, dry):
    buf = io.BytesIO(); wb.save(buf); buf.seek(0); buf.name = "rates.xlsx"
    return api(who).post("/api/commission/rates-upload", {"file": buf, "year": 2027, "month": 1, "dry_run": "1" if dry else "0"},
                         format="multipart")


def _row(ws, name):
    for row in ws.iter_rows(min_row=2):
        if row[1].value == name:
            return row
    raise AssertionError(name)


def test_rates_template_and_upload(api, hq, manager, wendy, cindy, jb, svc):
    from catalog.models import Service
    from compensation.models import CommissionPlan, ManagerCommission, MonthlyTarget
    assert api(manager).get("/api/commission/rates-template").status_code == 403
    wb = _wb(api, hq)
    assert wb.sheetnames == ["How to", "Staff rates", "Manager commission", "Item rates"]
    ws = wb["Staff rates"]
    assert ws["A2"].value == "STANDARD" and ws["H2"].value == 5
    r = _row(ws, wendy.name)
    r[3].value, r[4].value, r[6].value, r[7].value = "Own", 16000, 3, 6
    r[9].value, r[10].value, r[11].value = 18000, "", 2
    _row(ws, cindy.name)[4].value = "12,000"
    ws2 = wb["Manager commission"]
    ws2.append(["", wendy.name, wendy.phone, "Yes", "B", jb.code, 50000, 0.5, 0, 100, 0.5, 100, "", 1])
    ws3 = wb["Item rates"]
    for row in ws3.iter_rows(min_row=2):
        if row[1].value == "BC-003":
            row[4].value, row[5].value = "Own", 5
    # untouched workbook → no changes
    assert _up(api, hq, _wb(api, hq), True).data["change_count"] == 0
    res = _up(api, hq, wb, True).data
    assert res["error_count"] == 0, res["errors"]
    assert res["change_count"] == 5 and not res["saved"]
    assert not CommissionPlan.objects.filter(staff=wendy.staff_profile).exists()       # dry run saves nothing
    res = _up(api, hq, wb, False).data
    assert res["saved"]
    p = CommissionPlan.objects.get(staff=wendy.staff_profile)
    assert (p.rate_below, p.rate_achieved, p.tiers) == (D("3.00"), D("6.00"), [{"from": "18000.00", "to": "", "rate": "2.00"}])
    assert MonthlyTarget.objects.get(staff=cindy.staff_profile, year=2027, month=1).amount == D("12000")
    m = ManagerCommission.objects.get(staff=wendy.staff_profile)
    assert (m.kind, m.outlet_id, m.target, len(m.tiers)) == ("B", jb.pk, D("50000.00"), 2)
    it = Service.objects.get(sku="BC-003")
    assert (it.commission_mode, it.own_commission_rate) == ("OWN", D("5.00"))
    # mistakes: nothing saved, every problem listed
    wb = _wb(api, hq)
    _row(wb["Staff rates"], cindy.name)[3].value = "Sometimes"
    wb["Item rates"].append(["Service", "NOPE-1", "x", "Yes", "Normal", ""])
    wb["Manager commission"].append(["", cindy.name, cindy.phone, "Yes", "C", jb.code])
    res = _up(api, hq, wb, False).data
    assert not res["saved"] and res["error_count"] == 3
    # back to standard
    wb = _wb(api, hq)
    _row(wb["Staff rates"], wendy.name)[3].value = "Standard"
    assert _up(api, hq, wb, False).data["saved"]
    assert not CommissionPlan.objects.filter(staff=wendy.staff_profile).exists()
