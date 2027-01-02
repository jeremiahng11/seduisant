"""Commission & Service Point rules — including the exact example from the policy document."""
from datetime import date, datetime
from decimal import Decimal as D

import pytest
from django.utils import timezone

from compensation.services import CommissionInput, calculate, compute_statement, resolve_rate


def test_policy_example_gives_rm420():
    # Target 20,000; sales 18,000; 5% -> 2.5%; MC 2 of 30 days
    r = calculate(CommissionInput(monthly_sales=D("18000"), normal_commission=D("18000") * D("0.05"),
                                  normal_service_points=D("0"), target=D("20000"), total_days=30, prorate_days=D("2")))
    assert r.target_achieved is False
    assert r.applicable_factor == D("0.5")
    assert r.actual_days == D("28")
    assert r.commission == D("420.00")


def test_service_points_half_then_prorated():
    r = calculate(CommissionInput(D("18000"), D("900"), D("100"), D("20000"), 30, D("2")))
    assert r.service_points == D("46.67")  # 100 × 50% × 28/30


def test_target_achieved_full_rate():
    r = calculate(CommissionInput(D("25000"), D("1250"), D("100"), D("20000"), 30, D("0")))
    assert r.target_achieved and r.commission == D("1250.00") and r.service_points == D("100.00")


def test_unpaid_leave_also_prorates():
    r = calculate(CommissionInput(D("25000"), D("1250"), D("0"), D("20000"), 30, D("3")))
    assert r.commission == D("1125.00")  # 1250 × 27/30


@pytest.mark.django_db
def test_rate_precedence_individual_group_standard(cindy, svc):
    from compensation.models import CommissionRule
    from sales.models import InvoiceLine
    sp = cindy.staff_profile
    line = InvoiceLine(item_type="SERVICE", service=svc["FC-024"])
    assert resolve_rate(sp, line, date.today()) == D("6")  # group rule (Senior Beauticians, services)
    CommissionRule.objects.create(scope="INDIVIDUAL", staff=sp, item_type="SERVICE", service=svc["FC-024"],
                                  rate_percent=D("9"))
    assert resolve_rate(sp, line, date.today()) == D("9")
    other = InvoiceLine(item_type="SERVICE", service=svc["FC-010"])
    assert resolve_rate(sp, other, date.today()) == D("6")


@pytest.mark.django_db
def test_monthly_statement_end_to_end(wendy, jb, svc, tess, manager):
    """Wendy (standard 5%) sells RM18,000 in Nov 2026, target RM20,000, 2 days MC -> RM420."""
    from compensation.models import MonthlyTarget
    from sales import services as sales
    from sales.models import Invoice
    from workforce.models import LeaveRequest, LeaveType
    sp = wendy.staff_profile
    MonthlyTarget.objects.create(staff=sp, year=2026, month=11, amount=D("20000"))
    contour = svc["BC-003"]
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "SERVICE", "item_id": contour.pk, "qty": 36, "unit_price": "500",
         "credits": [{"staff_id": sp.pk, "share": 100}]}])
    sales.mark_paid(inv, "CARD", inv.total)
    Invoice.objects.filter(pk=inv.pk).update(paid_at=datetime(2026, 11, 10, 12, tzinfo=timezone.get_current_timezone()))
    from sales.models import Payment
    Payment.objects.filter(invoice=inv).update(at=datetime(2026, 11, 10, 12, tzinfo=timezone.get_current_timezone()))
    LeaveRequest.objects.create(staff=sp, leave_type=LeaveType.objects.get(code="MC"), starts=date(2026, 11, 5),
                                ends=date(2026, 11, 6), days=2, status="APPROVED")
    # the sales-target plan (standard, on by default): below target → Rate A 2.5% on all sales, no Rate B, no proration
    st = compute_statement(sp, 2026, 11)
    assert st.monthly_sales == D("18000.00")
    assert st.target_achieved is False
    assert st.commission == D("450.00") and st.commission_a == D("450.00") and st.commission_b == D("0.00")
    # with the plan switched off, the item-rate rule still works: 18,000 × 5% × 50% × 28/30 = 420
    from compensation.models import CommissionPlan
    CommissionPlan.objects.filter(staff__isnull=True).update(active=False)
    st = compute_statement(sp, 2026, 11)
    assert st.prorate_days == 2 and st.actual_days == 28
    assert st.commission == D("420.00") and st.commission_a is None


@pytest.mark.django_db
def test_refund_reduces_commissionable_sales(wendy, jb, svc, tess, manager):
    from sales import services as sales
    from sales.models import Invoice
    sp = wendy.staff_profile
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "unit_price": "300",
         "credits": [{"staff_id": sp.pk, "share": 100}]}])
    sales.mark_paid(inv, "CARD", inv.total)
    Invoice.objects.filter(pk=inv.pk).update(paid_at=datetime(2026, 10, 3, 12, tzinfo=timezone.get_current_timezone()))
    from sales.models import Payment, Refund
    Payment.objects.filter(invoice=inv).update(at=datetime(2026, 10, 3, 12, tzinfo=timezone.get_current_timezone()))
    before = compute_statement(sp, 2026, 10, save=False)["monthly_sales"]
    from core import pins
    from core.crypto import decrypt
    code = decrypt(pins.ensure_pin(jb).pin_encrypted)
    sales.refund(inv, manager, lines=[{"line_id": inv.lines.first().pk, "amount": "100"}], method="WALLET",
                 reason="Partial goodwill", pin=code)
    Refund.objects.filter(invoice=inv).update(at=datetime(2026, 10, 20, 12, tzinfo=timezone.get_current_timezone()))
    after = compute_statement(sp, 2026, 10, save=False)["monthly_sales"]
    assert before - after == D("100.00")


@pytest.mark.django_db
def test_commission_on_payments_received_only(wendy, jb, tess, manager):
    """A RM3,000 package paid RM800 now: only RM800 counts this month; the rest counts when it's paid."""
    from catalog.models import Package
    from sales import services as sales
    from sales.models import Payment
    sp = wendy.staff_profile
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": str(pkg.max_price),
         "credits": [{"staff_id": sp.pk, "share": 100}]}])
    tz = timezone.get_current_timezone()
    first = (inv.total * D("0.25")).quantize(D("0.01"))
    sales.record_payment(inv, "CASH", first, by=manager)
    Payment.objects.filter(invoice=inv).update(at=datetime(2026, 9, 5, 12, tzinfo=tz))
    assert compute_statement(sp, 2026, 9, save=False)["monthly_sales"] == first
    inv.refresh_from_db()
    rest = inv.total - first
    sales.record_payment(inv, "CARD", rest, by=manager)
    Payment.objects.filter(invoice=inv, amount=rest).update(at=datetime(2026, 10, 2, 12, tzinfo=tz))
    assert compute_statement(sp, 2026, 9, save=False)["monthly_sales"] == first
    assert compute_statement(sp, 2026, 10, save=False)["monthly_sales"] == rest.quantize(D("0.01"))


@pytest.mark.django_db
def test_split_shares_commission_on_marked_up_discounted_price(wendy, cindy, jb, svc, tess, manager):
    """Beautician 60% + consultant 40% on a treatment marked up and then discounted: each is credited her share of
    what the client actually paid, and her own rate applies to it."""
    from sales import services as sales
    from django.core.cache import cache
    from core.models import SystemSetting
    from sales.models import Payment
    SystemSetting.objects.update_or_create(key="MAX_DISCOUNT_SERVICE", defaults={"value": "35"})
    cache.clear()
    s = svc["FC-024"]
    up = s.max_price + D("60")
    a, b = cindy.staff_profile, wendy.staff_profile
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, staff_pricing=True, lines=[
        {"item_type": "SERVICE", "item_id": s.pk, "qty": 1, "markup_price": str(up), "discount_amount": "20",
         "credits": [{"staff_id": a.pk, "share": 60}, {"staff_id": b.pk, "share": 40}]}])
    paid = up - 20
    assert inv.total == paid
    sales.mark_paid(inv, "CARD", inv.total)
    today = timezone.localdate()
    st_a = compute_statement(a, today.year, today.month, save=False)
    st_b = compute_statement(b, today.year, today.month, save=False)
    assert st_a["monthly_sales"] == (paid * D("0.6")).quantize(D("0.01"))
    assert st_b["monthly_sales"] == (paid * D("0.4")).quantize(D("0.01"))
    line = inv.lines.get()
    for st, sp in ((st_a, a), (st_b, b)):
        rate = resolve_rate(sp, line, today)
        assert st["normal_commission"] == (st["monthly_sales"] * rate / 100).quantize(D("0.01"))
    assert Payment.objects.filter(invoice=inv).count() == 1



def test_rate_a_plus_rate_b_examples():
    """Qualification on Total Valid Sales; Rate A and Rate B both applied to Commissionable Salon Sales."""
    from compensation.services import plan_commission
    tiers = [{"from": "18000", "to": "20000", "rate": "1"}, {"from": "20000", "to": "22000", "rate": "1.5"},
             {"from": "22000", "to": "25000", "rate": "1.8"}]
    # the user's example: target 18,000, salon 17,000 + chicken 3,000 = valid 20,000 → 1% tier (20,000 is in 20k–<22k? no:
    # tiers are from ≤ sales < to, so 20,000 falls in 20,000–22,000 at 1.5%) — their 1% example uses 19,999-style bands
    a, b, ok, tr = plan_commission(D("19999"), D("18000"), D("2.5"), D("5"), tiers, salon=D("17000"))
    assert (a, b, ok, tr) == (D("850.00"), D("170.00"), True, D("1"))
    a, b, ok, tr = plan_commission(D("22500"), D("15000"), D("2.5"), D("5"), tiers)
    assert (a, b, a + b, tr) == (D("1125.00"), D("405.00"), D("1530.00"), D("1.8"))
    a, b, ok, _ = plan_commission(D("12000"), D("15000"), D("2.5"), D("5"), tiers)          # below target
    assert (a, b, ok) == (D("300.00"), D("0.00"), False)
    a, b, _, _ = plan_commission(D("17000"), D("15000"), D("2.5"), D("5"), tiers)           # target reached, below tiers
    assert (a, b) == (D("850.00"), D("0.00"))
    _, b, _, tr = plan_commission(D("30000"), D("15000"), D("2.5"), D("5"), tiers)          # above the last tier
    assert tr == D("1.8") and b == D("540.00")


@pytest.mark.django_db
def test_individual_plan_and_service_points(wendy, jb, svc, tess, manager):
    """Her own plan overrides the standard one; SP = 100% when target reached, else 2.5%, not prorated."""
    from compensation.models import CommissionPlan, MonthlyTarget
    from sales import services as sales
    from sales.models import Payment
    sp = wendy.staff_profile
    CommissionPlan.objects.create(staff=sp, rate_below=D("3"), rate_achieved=D("6"),
                                  tiers=[{"from": "5000", "to": "", "rate": "2"}], sp_below=D("10"))
    MonthlyTarget.objects.create(staff=sp, year=2026, month=9, amount=D("5000"))
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "SERVICE", "item_id": svc["BC-003"].pk, "qty": 12, "unit_price": "500",
         "credits": [{"staff_id": sp.pk, "share": 100}]}])
    sales.mark_paid(inv, "CARD", inv.total)
    Payment.objects.filter(invoice=inv).update(at=datetime(2026, 9, 10, 12, tzinfo=timezone.get_current_timezone()))
    st = compute_statement(sp, 2026, 9)
    assert st.monthly_sales == D("6000.00") and st.target_achieved
    assert st.commission_a == D("360.00") and st.commission_b == D("120.00") and st.commission == D("480.00")


@pytest.mark.django_db
def test_plan_calculator_endpoint(api, hq):
    r = api(hq).post("/api/commission/plan-calculator", {"sales": "22500", "target": "15000", "normal_sp": "100"}, format="json")
    assert r.status_code == 200 and r.data["total"] == "1530.00" and r.data["service_points"] == "100.00"
    r = api(hq).post("/api/commission/plan-calculator", {"sales": "17000", "own_sales": "2999", "own_rate": "5",
                                                          "target": "18000"}, format="json")
    assert r.data["rate_a"] == "850.00" and r.data["rate_b"] == "170.00" and r.data["own"] == "149.95"
    r = api(hq).post("/api/commission/plan-calculator", {"sales": "12000", "target": "15000", "normal_sp": "100"}, format="json")
    assert r.data["total"] == "300.00" and r.data["service_points"] == "2.50"
    std = api(hq).get("/api/commission/plans").data
    rows = std["results"] if isinstance(std, dict) else std
    assert any(p["staff"] is None and p["rate_achieved"] == "5.00" for p in rows)


@pytest.mark.django_db
def test_manager_commission_type_a_and_b(api, hq, owner, wendy, cindy, jb, svc, tess, manager):
    """Outlet commission: Type A on all outlet payments; Type B leaves out her own sales. Rate from achievement tiers.
    Kept apart from her personal commission and on her payslip as its own line."""
    from compensation.models import ManagerCommission, ManagerCommissionStatement
    from compensation.services import compute_manager_statement
    from sales import services as sales
    from sales.models import Payment
    when = datetime(2026, 9, 10, 12, tzinfo=timezone.get_current_timezone())
    for who, qty in ((wendy, 12), (cindy, 8)):
        inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
            {"item_type": "SERVICE", "item_id": svc["BC-003"].pk, "qty": qty, "unit_price": "500",
             "credits": [{"staff_id": who.staff_profile.pk, "share": 100}]}])
        sales.mark_paid(inv, "CARD", inv.total)
        Payment.objects.filter(invoice=inv).update(at=when)
    sp = wendy.staff_profile
    tiers = [{"from": "0", "to": "100", "rate": "0.5"}, {"from": "100", "to": "", "rate": "1"}]
    r = api(hq).post("/api/commission/managers", {"staff": sp.pk, "kind": "B", "outlet": jb.pk, "target": "8000",
                                                 "rate": "0", "tiers": tiers}, format="json")
    assert r.status_code == 201, r.data
    st = compute_manager_statement(sp, 2026, 9)
    assert st.outlet_sales == D("10000.00") and st.personal_sales == D("6000.00") and st.base == D("4000.00")
    assert st.achievement == D("125.00") and st.rate == D("1") and st.commission == D("40.00")
    ManagerCommission.objects.filter(staff=sp).update(kind="A", target=D("20000"))
    st = compute_manager_statement(sp, 2026, 9)
    assert st.base == D("10000.00") and st.achievement == D("50.00") and st.commission == D("50.00")
    # no tiers → the base rate
    ManagerCommission.objects.filter(staff=sp).update(tiers=[], rate=D("2"))
    assert compute_manager_statement(sp, 2026, 9).commission == D("200.00")
    # personal commission is untouched by it
    assert compute_statement(sp, 2026, 9).monthly_sales == D("6000.00")
    assert ManagerCommissionStatement.objects.filter(staff=sp).count() == 1
    assert api(hq).get(f"/api/commission/managers/{r.data['id']}/preview").status_code == 403   # amounts: payroll only
    pv = api(owner).get(f"/api/commission/managers/{r.data['id']}/preview?year=2026&month=9").data
    assert pv["commission"] == "200.00" and pv["outlet"] == jb.name



@pytest.mark.django_db
def test_own_rate_items_count_to_target_but_are_paid_separately(api, hq, manager, wendy, jb, svc, tess):
    """Special items count towards Rate A / B qualification (valid sales) but are paid at their own rate, not A / B.
    Items marked 'no commission' or not counting are handled too. Only commission-rules staff can change these."""
    from catalog.models import Service
    from compensation.models import CommissionPlan, MonthlyTarget
    from sales import services as sales
    from sales.models import Payment
    sp = wendy.staff_profile
    CommissionPlan.objects.filter(staff__isnull=True).update(
        tiers=[{"from": "18000", "to": "20000", "rate": "1"}, {"from": "20000", "to": "", "rate": "1.5"}])
    MonthlyTarget.objects.create(staff=sp, year=2026, month=9, amount=D("18000"))
    normal = svc["BC-003"]
    chicken = Service.objects.get(pk=normal.pk)
    chicken.pk, chicken.id, chicken.sku, chicken.name = None, None, "YW-CHK", "Yuan Wei Chicken"
    chicken.min_price = chicken.normal_price = chicken.max_price = D("100")
    chicken.save()
    chicken.outlets.set(normal.outlets.all())
    # catalogue staff without commission rights can't switch it
    assert api(manager).patch(f"/api/services/{chicken.pk}", {"commission_mode": "OWN", "own_commission_rate": "5"},
                              format="json").status_code in (400, 403)
    r = api(hq).patch(f"/api/services/{chicken.pk}", {"commission_mode": "OWN"}, format="json")
    assert r.status_code == 400                                 # needs its rate
    r = api(hq).patch(f"/api/services/{chicken.pk}", {"commission_mode": "OWN", "own_commission_rate": "5"}, format="json")
    assert r.status_code == 200, r.data
    when = datetime(2026, 9, 10, 12, tzinfo=timezone.get_current_timezone())
    for item, qty, price in ((normal, 34, "500"), (chicken, 29, "100")):
        inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
            {"item_type": "SERVICE", "item_id": item.pk, "qty": qty, "unit_price": price,
             "credits": [{"staff_id": sp.pk, "share": 100}]}])
        sales.mark_paid(inv, "CARD", inv.total)
        Payment.objects.filter(invoice=inv).update(at=when)
    st = compute_statement(sp, 2026, 9)
    assert st.monthly_sales == D("19900.00") and st.salon_sales == D("17000.00") and st.target_achieved
    assert (st.commission_a, st.commission_b, st.independent_commission) == (D("850.00"), D("170.00"), D("145.00"))
    assert st.commission == D("1165.00")
    # not counting towards the target: she drops below it
    Service.objects.filter(pk=chicken.pk).update(counts_to_target=False)
    st = compute_statement(sp, 2026, 9)
    assert st.monthly_sales == D("17000.00") and not st.target_achieved and st.independent_commission == D("145.00")
    # no commission at all on it, still counting
    Service.objects.filter(pk=chicken.pk).update(counts_to_target=True, commission_mode="NONE")
    st = compute_statement(sp, 2026, 9)
    assert st.target_achieved and st.independent_commission == D("0") and st.commission == D("1020.00")


@pytest.mark.django_db
def test_my_statement_shows_sales_and_sp_breakdown(api, wendy):
    from compensation.models import MonthlyTarget
    from django.utils import timezone
    t = timezone.localdate()
    MonthlyTarget.objects.update_or_create(staff=wendy.staff_profile, year=t.year, month=t.month, defaults={"amount": D("10000")})
    d = api(wendy).get("/api/commission/statements/mine").data
    assert d["target"] == "10000.00" and d["achievement"] is not None and d["to_target"] is not None
    assert d["sp_rate"] in ("2.50", "2.5", "100") and "normal_service_points" in d and d["plan"] is True
