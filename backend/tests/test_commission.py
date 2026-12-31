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
    st = compute_statement(sp, 2026, 11)
    assert st.monthly_sales == D("18000.00")
    assert st.target_achieved is False
    assert st.prorate_days == 2 and st.actual_days == 28
    assert st.commission == D("420.00")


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
