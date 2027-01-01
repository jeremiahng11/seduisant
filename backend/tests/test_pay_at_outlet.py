"""Pay at the outlet: no online payment, staff mark invoices paid, instalments for any invoice with a client."""
from decimal import Decimal as D

import pytest

from catalog.models import Package, Product
from people.models import PackageBalance

pytestmark = pytest.mark.django_db


def test_client_cant_pay_online_and_shop_waits_for_outlet(outlet_pay, api, tess, frontdesk, jb):
    p = Product.objects.filter(is_active=True, sold_in_eshop=True, is_backbar=False, outlets=jb).first()
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 1}]}, format="json")
    assert r.status_code == 200 and r.data["pay_at_outlet"] and not r.data["paid"]
    inv = r.data["invoice"]
    assert inv["status"] == "UNPAID"
    assert api(tess).post(f"/api/invoices/{inv['id']}/checkout", {}, format="json").data["code"] == "pay_at_outlet"
    assert not tess.client.products_owed.filter(product=p).exists()
    # staff take the payment at the counter → paid, product waits for collection
    paid = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CARD", "amount": inv["total"]}, format="json")
    assert paid.status_code == 200 and paid.data["status"] == "PAID"
    assert tess.client.products_owed.get(product=p).quantity == 1
    assert api(tess).get("/api/config").data["online_payments"] is False


def test_package_instalments(outlet_pay, api, cindy, frontdesk, tess, jb):
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    inv = api(cindy).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1}]}, format="json").data
    total = D(inv["total"])
    assert inv["instalments_allowed"]
    half = (total / 2).quantize(D("0.01"))
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": str(half)}, format="json")
    assert r.status_code == 200 and r.data["status"] == "UNPAID" and D(r.data["balance"]) == total - half
    bal = PackageBalance.objects.get(invoice_line_id=inv["lines"][0]["id"], note="")
    assert bal.sessions_left == pkg.sessions // 2 and bal.sessions_locked == pkg.sessions - pkg.sessions // 2
    assert bal.client_owing > 0
    # too much is refused; the rest completes it
    assert api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CARD", "amount": str(total)}, format="json").status_code == 400
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CARD", "amount": str(total - half)}, format="json")
    assert r.data["status"] == "PAID" and D(r.data["paid_amount"]) == total
    bal.refresh_from_db()
    assert (bal.sessions_left, bal.sessions_locked, bal.client_owing) == (pkg.sessions, 0, D("0"))
    assert PackageBalance.objects.filter(invoice_line_id=inv["lines"][0]["id"], note="").count() == 1


def test_no_instalments_for_walk_ins(outlet_pay, api, frontdesk, jb):
    p = Product.objects.filter(is_active=True, outlets=jb).first()
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 2}]},
                              format="json").data
    assert not inv["instalments_allowed"]
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": "1"}, format="json")
    assert r.status_code == 400 and "instalments" in r.data["detail"]


def test_instalments_for_treatments_and_products(outlet_pay, api, frontdesk, jb, tess, svc):
    """Any mix (treatments, products, packages) can be paid in instalments; 5 × a treatment unlocks sessions as she
    pays; products leave stock when it is fully paid."""
    from catalog.models import Stock
    p = Product.objects.filter(is_active=True, outlets=jb).first()
    s = svc["FC-024"]
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "SERVICE", "item_id": s.pk, "qty": 4}, {"item_type": "PRODUCT", "item_id": p.pk, "qty": 1}]},
        format="json").data
    assert inv["instalments_allowed"]
    total = D(inv["total"])
    half = (total / 2).quantize(D("0.01"))
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": str(half)}, format="json")
    assert r.status_code == 200 and r.data["status"] != "PAID", r.data
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv["id"], service=s)
    assert bal.sessions_left + bal.sessions_locked == 4 and bal.sessions_left >= 1 and bal.sessions_locked >= 1
    before = Stock.objects.filter(product=p, outlet=jb).values_list("quantity", flat=True).first()
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": str(total - half)}, format="json")
    assert r.data["status"] == "PAID"
    bal.refresh_from_db()
    assert (bal.sessions_left, bal.sessions_locked) == (4, 0)
    after = Stock.objects.filter(product=p, outlet=jb).values_list("quantity", flat=True).first()
    if before is not None:
        assert after == before - 1


def test_refund_status(api, hq, frontdesk, jb):
    p = Product.objects.filter(is_active=True, outlets=jb).first()
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 1}]},
                              format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    assert api(hq).post(f"/api/invoices/{inv['id']}/refund", {"full": True, "method": "ORIGINAL", "reason": "changed mind"},
                        format="json").status_code == 200
    assert api(hq).get(f"/api/invoices/{inv['id']}").data["refund_status"] == "REFUNDED"


def test_staff_booking_confirmed_unpaid_until_paid(outlet_pay, api, frontdesk, tess, jb, svc):
    from datetime import timedelta
    from django.utils import timezone
    from bookings.services import availability
    from people.models import StaffProfile
    s = svc["FC-024"]
    day = timezone.localdate() + timedelta(days=5)
    slots = availability(jb, s, day)
    slot = next(x for x in slots if x.get("staff"))
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": slot["staff"][0],
                                                  "start": slot["start"], "items": [{"service_id": s.pk}]}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["status"] == "CONFIRMED" and r.data["paid_at"] is None and D(r.data["amount_due"]) > 0
    p = api(frontdesk).post(f"/api/appointments/{r.data['id']}/pay", {"method": "CARD"}, format="json")
    assert p.status_code == 200 and p.data["paid_at"] and p.data["status"] == "CONFIRMED"


@pytest.fixture(autouse=True)
def _app_prices_on(db, settings):
    """These tests cover the in-app shop with prices switched on (APP_PRODUCT_PRICES)."""
    settings.SEDUISANT = {**settings.SEDUISANT, "APP_PRODUCT_PRICES": True}
    from django.core.cache import cache
    cache.clear()
