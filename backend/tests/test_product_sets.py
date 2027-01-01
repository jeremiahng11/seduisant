"""Set promos (several products for one price) and promotions created from the console."""
from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from catalog.models import Product
from sales.models import Invoice

pytestmark = pytest.mark.django_db


def _products(jb, n=3):
    out = []
    for i in range(n):
        p = Product.objects.create(sku=f"SET-P{i}", name=f"Set product {i}", min_price=D("50"), normal_price=D("150"),
                                   max_price=D(str(100 + 37 * i)))
        p.outlets.add(jb)
        out.append(p)
    return out


def test_set_sold_splits_into_products(api, owner, frontdesk, jb, tess):
    a, b, c = _products(jb)
    r = api(owner).post("/api/product-sets", {"name": "Glow trio", "price": "298", "outlets": [],
                                              "items": [{"product": a.pk, "qty": 1}, {"product": b.pk, "qty": 2}, {"product": c.pk, "qty": 1}]}, format="json")
    assert r.status_code == 201, r.data
    sid = r.data["id"]
    assert api(frontdesk).post("/api/product-sets", {"name": "x", "price": "1", "items": []}, format="json").status_code == 403
    live = api(frontdesk).get("/api/product-sets", {"live": 1, "outlet": jb.pk}).data
    assert sid in [s["id"] for s in live]
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk,
                                              "lines": [{"item_type": "SET", "item_id": sid, "qty": 2}]}, format="json")
    assert r.status_code == 201, r.data
    inv = Invoice.objects.get(pk=r.data["id"])
    assert inv.total == D("596.00") and inv.status == "UNPAID"            # no below-minimum approval for set lines
    lines = list(inv.lines.all())
    assert {l.product_id for l in lines} == {a.pk, b.pk, c.pk} and all(l.product_set_id == sid for l in lines)
    assert sum(l.qty for l in lines if l.product_id == b.pk) == 4
    assert sum((l.amount for l in lines), D("0")) == D("596.00")
    # a switched-off set can't be sold
    api(owner).patch(f"/api/product-sets/{sid}", {"is_active": False}, format="json")
    assert api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk,
                                                 "lines": [{"item_type": "SET", "item_id": sid, "qty": 1}]}, format="json").status_code == 400


def test_set_in_app_only_when_shown(api, owner, jb, tess):
    a, b = _products(jb, 2)
    sid = api(owner).post("/api/product-sets", {"name": "Duo", "price": "199", "items": [{"product": a.pk}, {"product": b.pk}]}, format="json").data["id"]
    assert sid not in [s["id"] for s in api(tess).get("/api/shop/sets", {"outlet": jb.pk}).data]
    api(owner).patch(f"/api/product-sets/{sid}", {"show_in_app": True}, format="json")
    assert sid in [s["id"] for s in api(tess).get("/api/shop/sets", {"outlet": jb.pk}).data]
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "SET", "item_id": sid, "qty": 1}]}, format="json")
    assert r.status_code in (200, 201), r.data


def test_create_promotion_from_console(api, owner, jb, svc):
    t = timezone.localdate()
    s = svc["FC-024"]
    r = api(owner).post("/api/promos", {"name": "CNY special", "starts": str(t), "ends": str(t + timedelta(days=10)),
                                        "outlets": [], "items": [{"service": s.pk, "promo_price": "88"}]}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["items"][0]["name"] == s.name and r.data["live"] is False
    pid = r.data["id"]
    assert api(owner).post(f"/api/promos/{pid}/authorise", {}, format="json").data["live"] is True
    # editing it means it must be authorised again
    r = api(owner).patch(f"/api/promos/{pid}", {"name": "CNY special 2"}, format="json")
    assert r.data["authorised_by"] is None


@pytest.fixture(autouse=True)
def _app_prices_on(db, settings):
    """These tests cover the in-app shop with prices switched on (APP_PRODUCT_PRICES)."""
    settings.SEDUISANT = {**settings.SEDUISANT, "APP_PRODUCT_PRICES": True}
    from django.core.cache import cache
    cache.clear()
