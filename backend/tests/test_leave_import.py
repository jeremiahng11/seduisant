"""Leave entitlements by Excel template, and reset to 0."""
import io
from decimal import Decimal as D

import openpyxl
import pytest
from django.utils import timezone

from workforce.models import LeaveEntitlement, LeaveType

pytestmark = pytest.mark.django_db


def test_template_import_preview_apply_and_reset(api, owner, wendy, cindy):
    year = timezone.localdate().year
    al = LeaveType.objects.get_or_create(code="AL", defaults={"name": "Annual leave"})[0]
    mc = LeaveType.objects.get_or_create(code="MC", defaults={"name": "Medical leave"})[0]
    r = api(owner).get("/api/hr/leave-template")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    head = [c.value for c in ws[1]]
    assert head[:4] == ["Staff code", "Mobile", "Name", "Outlet"] and "AL" in head and "UL" not in head
    rows = {ws.cell(i, 3).value: i for i in range(2, ws.max_row + 1)}
    wrow = rows[wendy.name]
    ws.cell(wrow, head.index("AL") + 1).value = 12
    ws.cell(wrow, head.index("MC") + 1).value = 14.5
    ws.cell(rows[cindy.name], head.index("AL") + 1).value = "abc"
    ws.append(["", "0100000000", "Nobody Here", "", 5])
    buf = io.BytesIO(); wb.save(buf)
    up = lambda apply: api(owner).post("/api/hr/leave-import", {"file": io.BytesIO(buf.getvalue()), "apply": apply},  # noqa: E731
                                        format="multipart").data
    pre = up("0")
    w = next(c for c in pre["changes"] if c["name"] == wendy.name)
    assert w["changes"]["AL"]["to"] == "12.0" and w["changes"]["MC"]["to"] == "14.5"
    assert pre["unmatched"][0]["name"] == "Nobody Here" and pre["errors"][0]["name"] == cindy.name
    assert not LeaveEntitlement.objects.filter(staff=wendy.staff_profile, leave_type=al, year=year, days=12).exists()
    assert up("1")["applied"] is True
    assert LeaveEntitlement.objects.get(staff=wendy.staff_profile, leave_type=mc, year=year).days == D("14.5")
    r = api(owner).post("/api/hr/leave-reset", {"all": True, "confirm": "RESET"}, format="json")
    assert r.status_code == 200
    assert LeaveEntitlement.objects.get(staff=wendy.staff_profile, leave_type=al, year=year).days == 0
