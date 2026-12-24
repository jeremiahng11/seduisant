"""Roles, user groups and 'what can this person do' (Access control); staff invoicing, roster and team leave."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from core.models import AccessGroup, AuditLog, Role
from core.permissions import AREAS, CAPS
from people.models import Client
from tests.conftest import user

pytestmark = pytest.mark.django_db


def test_every_feature_is_shown_once():
    listed = [c for _, keys in AREAS for c in keys]
    assert sorted(listed) == sorted(CAPS) and len(listed) == len(set(listed))


def test_staff_sees_only_her_own_things(api, cindy):
    assert cindy.role == Role.STAFF
    c = api(cindy)
    for url in ("/api/users", "/api/payroll/salaries", "/api/audit", "/api/pins/today", "/api/access/features",
                "/api/transactions"):
        assert c.get(url).status_code in (403, 404), url
    caps = cindy.caps
    assert {"invoices.create", "sales.pos", "roster.view", "bookings.own"} <= caps
    assert not caps & {"payroll.view", "pins.hold", "pins.request", "users.manage", "reports.outlet", "staff.outlet",
                       "outlet.settings", "catalog.manage", "audit.outlet"}


def test_outlet_manager_runs_outlet_without_payslips_or_pin_control(manager):
    caps = manager.caps
    assert {"outlet.settings", "staff.outlet", "roster.view", "hr.approve_outlet", "invoices.create", "sales.pos"} <= caps
    assert not caps & {"payroll.view", "payroll.manage", "pins.hold", "users.manage"}


def test_role_switch_off_then_group_switch_on(api, hq, cindy, wendy):
    # HQ switches off taking payments for every beautician...
    staff_caps = set(api(hq).get("/api/access/features").data["roles"][-2]["caps"])
    r = api(hq).put("/api/access/roles/STAFF", {"caps": sorted(staff_caps - {"sales.pos"})}, format="json")
    assert r.status_code == 200
    assert "sales.pos" not in user(cindy.phone).caps and "invoices.create" in user(cindy.phone).caps
    log = AuditLog.objects.filter(action="access.role_change").latest("id")
    assert log.after["switched_off"] == ["sales.pos"]
    # ...then gives it back to a group with one senior beautician in it
    g = api(hq).post("/api/access/groups", {"name": "Senior beauticians", "caps": ["sales.pos"],
                                             "members": [wendy.pk]}, format="json")
    assert g.status_code == 201, g.data
    assert "sales.pos" in user(wendy.phone).caps and "sales.pos" not in user(cindy.phone).caps
    why = {f["cap"]: f for f in api(hq).get(f"/api/access/users/{wendy.pk}").data["features"]}
    assert why["sales.pos"]["allowed"] and "group: Senior beauticians" in why["sales.pos"]["why"]
    assert any(w.startswith("switched off for all") for w in why["sales.pos"]["why"])
    who = api(hq).get("/api/access/who?cap=sales.pos").data["people"]
    assert wendy.pk in [p["id"] for p in who] and cindy.pk not in [p["id"] for p in who]


def test_only_owner_hands_out_salary_access(api, owner, hq, accounts, cindy):
    assert api(hq).post("/api/access/groups", {"name": "Payroll team", "caps": ["payroll.view"]},
                        format="json").status_code == 403
    assert api(hq).put("/api/access/roles/HR_ADMIN", {"caps": ["hr.manage", "payroll.view"]},
                       format="json").status_code == 403
    assert api(hq).put("/api/access/roles/HQ_ADMIN", {"caps": ["users.manage"]}, format="json").status_code == 403
    g = api(owner).post("/api/access/groups", {"name": "Payroll team", "caps": ["payroll.view"],
                                                "members": [accounts.pk, cindy.pk]}, format="json")
    assert g.status_code == 201
    assert "payroll.view" in user(cindy.phone).caps and "payroll.view" in user(accounts.phone).caps
    # HQ can't move people in or out of that group either
    gid = g.data["id"]
    assert api(hq).patch(f"/api/access/groups/{gid}", {"members": []}, format="json").status_code == 403
    assert api(hq).patch(f"/api/users/{cindy.pk}", {"access_groups": []}, format="json").status_code == 400



def test_payroll_is_a_separate_group_for_chosen_finance_people(api, owner, hq, accounts):
    from core.models import User
    g = AccessGroup.objects.get(name="Payroll")
    assert set(g.caps) == {"payroll.view", "payroll.manage"} and not g.members.exists()
    assert "payroll.view" not in user(accounts.phone).caps           # Finance by default: accounts, not payroll
    other = User.objects.create_user("+60199990002", "x" * 10, name="Finance Two", role=Role.ACCOUNTS)
    assert api(hq).patch(f"/api/users/{accounts.pk}", {"access_groups": [g.pk]}, format="json").status_code == 400
    assert api(owner).patch(f"/api/users/{accounts.pk}", {"access_groups": [g.pk]}, format="json").status_code == 200
    assert "payroll.view" in user(accounts.phone).caps and "payroll.view" not in user(other.phone).caps
    assert api(accounts).get("/api/payroll/salaries").status_code == 200
    assert api(other).get("/api/payroll/salaries").status_code == 403


def test_staff_invoices_finds_client_sends_and_takes_payment(api, cindy):
    from catalog.models import Package, Product, Service
    from core.models import Outlet, User
    other = Outlet.objects.exclude(pk=cindy.outlet_id).first()
    u = User.objects.create_user("+60199990001", name="Far Away Client", role=Role.CLIENT)
    other_outlet_client = Client.objects.create(user=u, code="FAR001", home_outlet=other)
    c = api(cindy)
    found = c.get(f"/api/clients?q={other_outlet_client.code}").data["results"]
    assert [x["id"] for x in found] == [other_outlet_client.pk]               # exact client code: anyone
    svc, prd = Service.objects.filter(is_active=True).first(), Product.objects.filter(is_active=True).first()
    lines = [{"item_type": "SERVICE", "item_id": svc.pk, "qty": 1, "unit_price": str(svc.normal_price)},
             {"item_type": "PRODUCT", "item_id": prd.pk, "qty": 2, "unit_price": str(prd.normal_price)}]
    pkg = Package.objects.filter(is_active=True).first()
    if pkg:
        lines.append({"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": str(pkg.normal_price)})
    r = c.post("/api/invoices", {"client": other_outlet_client.pk, "lines": lines}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["currency"] == "MYR"
    inv = r.data["id"]
    assert c.post(f"/api/invoices/{inv}/send", {}, format="json").status_code == 200
    assert inv in [i["id"] for i in c.get("/api/invoices").data["results"]]
    assert c.get(f"/api/invoices/{inv}/pdf").status_code == 200
    paid = c.post(f"/api/invoices/{inv}/pay", {"method": "CASH", "amount": r.data["total"]}, format="json")
    assert paid.status_code == 200 and paid.data["status"] == "PAID"


def test_staff_sees_outlet_roster_and_who_is_on_leave(api, cindy, wendy, manager):
    from people.models import Shift
    from workforce.models import LeaveRequest, LeaveType
    day = timezone.localdate() + timedelta(days=45)
    Shift.objects.update_or_create(staff=wendy.staff_profile, date=day,
                                   defaults={"outlet_id": cindy.outlet_id, "published": True})
    mc = LeaveType.objects.filter(code="MC").first() or LeaveType.objects.first()
    LeaveRequest.objects.create(staff=wendy.staff_profile, leave_type=mc, starts=day, ends=day, days=Decimal("1"),
                                reason="private reason", status=LeaveRequest.Status.APPROVED)
    c = api(cindy)
    shifts = c.get(f"/api/shifts?date={day.isoformat()}").data
    shifts = shifts["results"] if isinstance(shifts, dict) else shifts
    assert wendy.staff_profile.pk in [s["staff"] for s in shifts]
    assert c.post("/api/shifts", {"staff": cindy.staff_profile.pk, "outlet": cindy.outlet_id,
                                  "date": day.isoformat()}, format="json").status_code == 403
    away = c.get(f"/api/team-leave?from={day.isoformat()}&to={day.isoformat()}").data
    row = next(r for r in away if r["name"] == wendy.name)
    assert row["code"] == mc.code and "reason" not in row and "document" not in row
