"""Salary confidentiality and role scoping."""
import pytest

pytestmark = pytest.mark.django_db

from core.permissions import caps_for


@pytest.mark.parametrize("path", ["/api/payroll/salaries", "/api/commission/statements", "/api/payroll/items"])
def test_accounts_has_no_salary_access(api, accounts, path):
    assert api(accounts).get(path).status_code == 403


def test_accounts_have_no_payroll_unless_the_owner_grants_it(accounts):
    # Finance by default: sales reports, not salaries. The Owner can add chosen Finance people to the Payroll group.
    assert "payroll.view" not in caps_for(accounts) and "payroll.manage" not in caps_for(accounts)


def test_only_owner_sees_salaries_by_default(api, owner, hq, hr, manager):
    assert api(owner).get("/api/payroll/salaries").status_code == 200
    for u in (hq, hr, manager):
        assert api(u).get("/api/payroll/salaries").status_code == 403


def test_accounts_still_gets_sales_reports(api, accounts):
    assert api(accounts).get("/api/dashboard").status_code == 200
    assert api(accounts).get("/api/invoices").status_code == 200


def test_staff_endpoints_never_include_salary(api, hq):
    rows = api(hq).get("/api/staff").json()["results"]
    assert rows and not any("salary" in k for k in rows[0])


def test_manager_scoped_to_own_outlet(api, manager):
    rows = api(manager).get("/api/outlets").json()["results"]
    assert [r["id"] for r in rows] == [manager.outlet_id]


def test_staff_sees_own_commission_only(api, cindy, wendy):
    r = api(cindy).get("/api/commission/statements/mine?year=2026&month=12")
    assert r.status_code == 200 and "commission" in r.json()
    assert api(cindy).get("/api/commission/statements").status_code == 403


def test_hr_admin_cannot_grant_payroll(api, hr, cindy):
    assert api(hr).patch(f"/api/users/{cindy.pk}", {"extra_caps": ["payroll.view"]}, format="json").status_code == 403


def test_calculator_endpoint_matches_policy(api, hq):
    r = api(hq).post("/api/commission/calculator", {"monthly_sales": 18000, "rate_percent": 5, "target": 20000,
                                                    "total_days": 30, "ul_mc_days": 2}, format="json")
    assert r.json()["commission"] == "420.00"
