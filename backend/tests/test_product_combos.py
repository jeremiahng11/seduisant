"""Combo prices: e.g. DH Mask RM148/box, buy 3 free 2 = 5 boxes for RM444."""
from decimal import Decimal as D

import pytest

from catalog.models import Product

pytestmark = pytest.mark.django_db


@pytest.fixture
def mask(jb):
    p = Product.objects.filter(is_active=True, sold_in_eshop=True, is_backbar=False, outlets=jb).first()
    Product.objects.filter(pk=p.pk).update(normal_price=148, min_price=148, max_price=148)
    p.refresh_from_db()
    return p


def test_hq_sets_combo_staff_sells_it(api, hq, frontdesk, cindy, jb, mask):
    assert api(frontdesk).post("/api/product-combos", {"product": mask.pk, "buy_qty": 3, "free_qty": 2, "price": "444"},
                               format="json").status_code == 403
    r = api(hq).post("/api/product-combos", {"product": mask.pk, "buy_qty": 3, "free_qty": 2, "price": "444"}, format="json")
    assert r.status_code == 201 and r.data["title"] == "Buy 3 free 2" and r.data["units"] == 5
    cid = r.data["id"]
    p = api(frontdesk).get(f"/api/products/{mask.pk}").data
    assert p["combos"][0]["price"] == "444.00"
    # sell 2 combos on an invoice: 2 × RM444, 10 boxes; no discount limit applies (fixed price)
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [
        {"item_type": "PRODUCT", "item_id": mask.pk, "combo_id": cid, "qty": 2}]}, format="json")
    assert inv.status_code == 201, inv.data
    line = inv.data["lines"][0]
    assert D(inv.data["total"]) == 888 and line["units"] == 10 and "Buy 3 free 2" in line["description"]
    assert api(frontdesk).get(f"/api/invoices/{inv.data['id']}/pdf").status_code == 200
    # switched off: can't be sold any more
    api(hq).patch(f"/api/product-combos/{cid}", {"is_active": False}, format="json")
    bad = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [
        {"item_type": "PRODUCT", "item_id": mask.pk, "combo_id": cid, "qty": 1}]}, format="json")
    assert bad.status_code == 400 and bad.data["code"] == "combo_not_live"
    from core.models import AuditLog
    assert AuditLog.objects.filter(action__startswith="catalog.combo").count() >= 2


def test_client_buys_combo_in_app(api, hq, tess, jb, mask):
    c = api(hq).post("/api/product-combos", {"product": mask.pk, "buy_qty": 3, "free_qty": 2, "price": "444"}, format="json").data
    item = {"item_type": "PRODUCT", "item_id": mask.pk, "combo_id": c["id"], "qty": 1}
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [item]}, format="json")
    assert r.status_code == 400                                     # not shown in the app yet
    api(hq).patch(f"/api/product-combos/{c['id']}", {"show_in_app": True}, format="json")
    assert api(tess).get(f"/api/products/{mask.pk}").data["combos"][0]["units"] == 5
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [item]}, format="json")
    assert r.status_code == 200 and r.data["paid"] and D(r.data["invoice"]["total"]) == 444
    assert tess.client.products_owed.get(product=mask).quantity == 5   # 5 boxes to collect


@pytest.fixture(autouse=True)
def _app_prices_on(db, settings):
    """These tests cover the in-app shop with prices switched on (APP_PRODUCT_PRICES)."""
    settings.SEDUISANT = {**settings.SEDUISANT, "APP_PRODUCT_PRICES": True}
    from django.core.cache import cache
    cache.clear()
