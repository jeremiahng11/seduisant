"""Refunds give back what was sold: package sessions are taken off, products come back, never more than received."""
from decimal import Decimal as D

import pytest

from catalog.models import Package, Product, Stock
from people.models import PackageBalance
from sales import services as sales
from sales.models import Invoice

pytestmark = pytest.mark.django_db


def test_full_refund_takes_back_sessions(api, hq, manager, jb, tess):
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": str(pkg.max_price)}])
    sales.record_payment(inv, "CASH", inv.total, by=manager)
    bal = PackageBalance.objects.get(invoice_line__invoice=inv, note="")
    assert bal.sessions_left == pkg.sessions
    line = api(hq).get(f"/api/invoices/{inv.pk}").data["lines"][0]
    assert line["sessions_unused"] == pkg.sessions
    r = api(hq).post(f"/api/invoices/{inv.pk}/refund", {"full": True, "method": "ORIGINAL", "reason": "Changed mind"}, format="json")
    assert r.status_code == 200, r.data
    bal.refresh_from_db()
    assert bal.sessions_left == 0 and bal.sessions_locked == 0 and r.data["is_full"]


def test_instalment_package_refund_only_what_was_paid(api, hq, manager, jb, tess):
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": str(pkg.max_price)}])
    part = (inv.total / 2).quantize(D("0.01"))
    sales.record_payment(inv, "CASH", part, by=manager)
    line = inv.lines.get()
    over = {"lines": [{"line_id": line.pk, "amount": str(part + 1)}], "method": "ORIGINAL", "reason": "x"}
    assert api(hq).post(f"/api/invoices/{inv.pk}/refund", over, format="json").status_code == 400
    r = api(hq).post(f"/api/invoices/{inv.pk}/refund", {"full": True, "method": "ORIGINAL", "reason": "Cancelled"}, format="json")
    assert r.status_code == 200, r.data
    assert D(str(r.data["amount"])) == part
    assert sum(b.sessions_left + b.sessions_locked for b in PackageBalance.objects.filter(invoice_line=line)) == 0


def test_rounded_invoice_never_refunds_more_than_received(api, hq, frontdesk, jb, svc):
    s = svc["FC-024"]
    from catalog.models import Service
    Service.objects.filter(pk=s.pk).update(max_price=D("201.25"), normal_price=D("201.25"), min_price=D("100"))
    inv = sales.create_invoice(outlet=jb, client=None, channel="POS", by=hq, lines=[
        {"item_type": "SERVICE", "item_id": s.pk, "qty": 1}])
    assert inv.total == D("201.25")
    sales.record_payment(inv, "CASH", D("201.20"), by=frontdesk, rounding="-0.05")
    r = api(hq).post(f"/api/invoices/{inv.pk}/refund", {"full": True, "method": "ORIGINAL", "reason": "x"}, format="json")
    assert r.status_code == 200, r.data
    assert D(str(r.data["amount"])) == D("201.20") and r.data["is_full"]


def test_products_back_in_stock(api, hq, manager, jb, tess):
    p = Product.objects.create(sku="RF-1", name="Serum", min_price=D("50"), normal_price=D("80"), max_price=D("80"))
    p.outlets.add(jb)
    from catalog import stock
    stock.move(p, jb, 10, stock.K.IN, manager)
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=manager, lines=[
        {"item_type": "PRODUCT", "item_id": p.pk, "qty": 3}])
    sales.record_payment(inv, "CASH", inv.total, by=manager)
    assert Stock.objects.get(product=p, outlet=jb).quantity == 7
    line = inv.lines.get()
    r = api(hq).post(f"/api/invoices/{inv.pk}/refund", {"lines": [{"line_id": line.pk, "amount": "80", "return_units": 1}],
                                                        "method": "ORIGINAL", "reason": "Damaged box"}, format="json")
    assert r.status_code == 200, r.data
    assert Stock.objects.get(product=p, outlet=jb).quantity == 8
    assert api(hq).get(f"/api/invoices/{inv.pk}").data["lines"][0]["units_returned"] == 1
    r = api(hq).post(f"/api/invoices/{inv.pk}/refund", {"full": True, "back_in_stock": True, "method": "ORIGINAL", "reason": "x"},
                     format="json")
    assert r.status_code == 200, r.data
    assert Stock.objects.get(product=p, outlet=jb).quantity == 10
    assert Invoice.objects.get(pk=inv.pk).refunded == inv.total
