"""EPF / SOCSO / SKBBK / EIS amounts against published figures, and the monthly payroll run."""
from datetime import date
from decimal import Decimal as D

import pytest

from compensation import statutory as st


@pytest.mark.parametrize("wage,ee,er", [
    (3000, 330, 390), (5000, 550, 650), (10000, 1100, 1200),   # KWSP Third Schedule rows
    (6250, 693, 756),                                          # MAICSA worked example (band 6,200.01–6,300)
    (1510, 168, 198),                                          # RM20 band 1,500.01–1,520: 167.20 → 168
    (25000, 2750, 3000),                                       # above RM20,000: straight 11% / 12%
])
def test_epf_citizen_under_60(wage, ee, er):
    assert st.epf(D(wage), "MY", 35) == (D(ee), D(er))


def test_epf_other_categories():
    assert st.epf(D("510"), "MY", 62) == (D(0), D(21))           # 60+: employer 4% only (band 500.01–520)
    assert st.epf(D("3000.50"), "FOREIGN", 30) == (D(61), D(61))  # foreign 2% + 2%, cents rounded up
    # a bonus pushing the month over RM5,000 keeps the employer at 13%
    assert st.epf(D("5600"), "MY", 30, wages_excl_bonus=D("4600"))[1] == D(728)


@pytest.mark.parametrize("wage,cat,ee,sk,er", [
    (3000, 1, "14.75", "22.15", "51.65"),
    (1750, 1, "8.75", "13.15", "30.65"),
    (6500, 1, "29.75", "44.65", "104.15"),   # above the RM6,000 ceiling
    (6500, 2, "0", "44.65", "74.40"),        # Second Category: employer only (+ SKBBK)
])
def test_socso_official_table(wage, cat, ee, sk, er):
    assert st.socso(D(wage), cat) == (D(ee), D(sk), D(er))


def test_eis_and_skbbk_opt_out():
    assert st.eis(D(3000)) == (D("5.90"), D("5.90"))
    assert st.eis(D(5000)) == (D("9.90"), D("9.90"))
    assert st.eis(D(9000)) == (D("11.90"), D("11.90"))
    assert st.socso(D(3000), 1, skbbk=False)[1] == 0


@pytest.mark.django_db
def test_payroll_run_publish_and_payslip(api, owner, cindy, accounts):
    from compensation.models import PayItem, Payslip, SalaryProfile
    sp = cindy.staff_profile
    SalaryProfile.objects.update_or_create(staff=sp, defaults=dict(
        basic_salary=D("2500"), fixed_allowance=D("200"), effective_from=date(2026, 1, 1),
        date_of_birth=date(1995, 5, 1), pcb_monthly=D("25"), epf_no="12345678"))
    c = api(owner)
    for kind, label, amt in (("OVERTIME", "Extra hours", "150"), ("BONUS", "Year-end bonus", "500"),
                             ("REIMBURSEMENT", "Grab claim", "40"), ("DEDUCTION", "Salary advance", "100")):
        assert c.post("/api/payroll/items", {"staff": sp.pk, "year": 2026, "month": 12, "kind": kind,
                                             "label": label, "amount": amt}, format="json").status_code == 201
    r = c.post("/api/payroll/run", {"year": 2026, "month": 12}, format="json")
    assert r.status_code == 200, r.data
    p = Payslip.objects.get(staff=sp, year=2026, month=12)
    s = p.statutory
    # EPF wages: 2500 + 200 + 500 bonus (no overtime, no claim) = 3200 → 352 / 416 (13%: bonus excluded for the rate)
    assert [D(s[k]) for k in ("epf_wages", "epf_employee", "epf_employer")] == [D(3200), D(352), D(416)]
    # SOCSO / EIS wages: 2500 + 200 + 150 overtime (no bonus) = 2850 → band 2,800–2,900
    assert [D(s[k]) for k in ("socso_wages", "socso_employee", "skbbk_employee", "socso_employer")] == \
        [D(2850), D("14.25"), D("21.35"), D("49.85")]
    assert [D(s["eis_employee"]), D(s["eis_employer"])] == [D("5.70"), D("5.70")]
    assert p.gross == D("3390.00")                                   # 2500+200+150+500+40
    assert p.deductions == D("352") + D("14.25") + D("21.35") + D("5.70") + D("25") + D("100")
    assert p.net == p.gross - p.deductions
    assert D(s["hrd_levy"]) == D("27.00")                                  # 1% of 2,700
    # not visible to her until published
    assert not api(cindy).get("/api/payroll/payslips?mine=1").data["results"]
    assert c.post("/api/payroll/publish", {"year": 2026, "month": 12}, format="json").data["published"] >= 1
    mine = api(cindy).get("/api/payroll/payslips?mine=1").data["results"]
    assert len(mine) == 1 and api(cindy).get(f"/api/payroll/payslips/{p.pk}/pdf").status_code == 200
    # published month is locked
    assert c.post("/api/payroll/run", {"year": 2026, "month": 12}, format="json").status_code == 400
    assert c.post("/api/payroll/items", {"staff": sp.pk, "year": 2026, "month": 12, "kind": "BONUS",
                                         "label": "late", "amount": "1"}, format="json").status_code == 400
    summ = c.get("/api/payroll/summary?year=2026&month=12").data
    assert D(summ["to_pay"]["EPF (KWSP)"]) >= D("768")
    assert c.get("/api/payroll/summary?year=2026&month=12&export=csv").status_code == 200
    # Finance without the Payroll group can't see any of it
    assert api(accounts).get("/api/payroll/summary?year=2026&month=12").status_code == 403


def test_payroll_commission_unpaid_leave_and_paid(api, owner, cindy):
    from compensation.models import CommissionStatement, Payslip, SalaryProfile
    from workforce.models import LeaveRequest, LeaveType
    sp = cindy.staff_profile
    SalaryProfile.objects.update_or_create(staff=sp, defaults=dict(basic_salary=D("2600"), fixed_allowance=D("0"),
                                                                   effective_from=date(2026, 1, 1), bank_name="Maybank",
                                                                   bank_account_last4="4417"))
    ul = LeaveType.objects.get_or_create(code="UL", defaults={"name": "Unpaid leave", "paid": False})[0]
    LeaveType.objects.filter(pk=ul.pk).update(paid=False)
    LeaveRequest.objects.create(staff=sp, leave_type=ul, starts=date(2026, 11, 3), ends=date(2026, 11, 4), days=2, status="APPROVED")
    c = api(owner)
    assert c.post("/api/payroll/run", {"year": 2026, "month": 11}, format="json").status_code == 200
    # commission worked out by the run itself
    assert CommissionStatement.objects.filter(staff=sp, year=2026, month=11).exists()
    p = Payslip.objects.get(staff=sp, year=2026, month=11)
    ul_line = next(x for x in p.lines if x["label"].startswith("Unpaid leave"))
    assert D(ul_line["amount"]) == D("-200.00") and p.gross == D("2400.00")     # 2600 / 26 × 2 days
    # can't be paid before it's published
    pay = {"year": 2026, "month": 11, "method": "BANK", "ref": "MBB-BATCH-11", "paid_on": "2026-11-30"}
    assert c.post("/api/payroll/mark-paid", pay, format="json").status_code == 400
    c.post("/api/payroll/publish", {"year": 2026, "month": 11}, format="json")
    assert CommissionStatement.objects.get(staff=sp, year=2026, month=11).status == "APPROVED"
    r = c.post("/api/payroll/mark-paid", pay, format="json")
    assert r.status_code == 200, r.data
    row = next(x for x in r.data["rows"] if x["staff"] == sp.pk)
    assert row["paid"] and row["paid_ref"] == "MBB-BATCH-11" and row["account_last4"] == "4417"
    assert c.post("/api/payroll/mark-paid", pay, format="json").status_code == 400          # already paid
    assert c.get("/api/payroll/summary?year=2026&month=11&export=csv&list=payment").status_code == 200
    assert api(cindy).get("/api/payroll/payslips?mine=1").data["results"][0]["paid_on"] == "2026-11-30"
    assert c.post("/api/payroll/mark-paid", {**pay, "undo": True}, format="json").data["paid_count"] == 0
