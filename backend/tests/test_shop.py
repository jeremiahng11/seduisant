import pytest
"""Client app shop: buy treatments, packages and products; then book with what she bought."""
from bookings import services as bk
from tests.conftest import at


def _rows(r):
    return r.data["results"] if isinstance(r.data, dict) else r.data


def test_clients_see_products_and_only_treatments_they_own(api, tess, frontdesk, jb, svc):
    prods = _rows(api(tess).get("/api/products"))
    assert prods and "min_price" not in prods[0] and "max_price" not in prods[0]
    assert _rows(api(tess).get("/api/packages")) == []
    assert _rows(api(tess).get("/api/services")) == [] or all(
        tess.client.packages.filter(service_id=s["id"], sessions_left__gt=0).exists() for s in _rows(api(tess).get("/api/services")))
    assert _rows(api().get("/api/services")) == []
    # staff sell her a treatment → now she sees it
    from sales import services as sales
    s = svc["FC-024"]
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                               lines=[{"item_type": "SERVICE", "item_id": s.pk, "qty": 1, "unit_price": str(s.normal_price), "credits": []}])
    from people.models import PackageBalance
    PackageBalance.objects.create(client=tess.client, service=s, sessions_total=3, sessions_left=3, reference=inv.code)
    assert s.pk in [x["id"] for x in _rows(api(tess).get("/api/services"))]
    assert "min_price" not in _rows(api(tess).get("/api/services"))[0]


def test_client_cannot_book_what_she_does_not_own(api, tess, jb, cindy, svc):
    from core.errors import BusinessError
    import pytest as _p
    with _p.raises(BusinessError) as e:
        bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(5, 11),
                          items=[{"service_id": svc["FC-024"].pk}], by=tess)
    assert e.value.code == "own_sessions_only"


def test_shop_sells_products_only(api, tess, jb, svc):
    from catalog.models import Product
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk}]}, format="json")
    assert r.status_code == 400 and r.data["code"] == "products_only"
    prod = Product.objects.filter(is_active=True, sold_in_eshop=True, is_backbar=False, outlets=jb).first()
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "PRODUCT", "item_id": prod.pk, "qty": 2}]}, format="json")
    assert r.status_code == 200 and r.data["paid"]
    assert tess.client.products_owed.get(product=prod).quantity == 2


def test_buy_then_book_with_bought_treatment(pay_at_booking, api, tess, jb, cindy, svc):
    from catalog.models import Package, Product
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    prod = Product.objects.filter(is_active=True, sold_in_eshop=True, is_backbar=False, outlets=jb).first()
    s = svc["FC-024"]
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [
        {"item_type": "SERVICE", "item_id": s.pk, "qty": 2},
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1},
        {"item_type": "PRODUCT", "item_id": prod.pk, "qty": 1}]}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["paid"] and r.data["invoice"]["status"] == "PAID" and r.data["invoice"]["channel"] == "APP"
    c = tess.client
    bal = c.packages.get(service=s, reference=r.data["invoice"]["code"])
    assert bal.sessions_left == 2 and bal.note == "Bought in the app"
    assert c.packages.filter(package=pkg).exists()
    owed = c.products_owed.get(product=prod)
    assert owed.status == "ACTIVE" and owed.outlet == jb and owed.quantity == 1
    # book with the bought session: nothing to pay
    a = bk.create_booking(client=c, outlet=jb, therapist=cindy.staff_profile, start=at(5, 11),
                          items=[{"service_id": s.pk, "package_balance_id": bal.pk}], by=tess)
    assert a.status == "CONFIRMED" and a.amount_due == 0
    # shows in her invoices
    mine = api(tess).get("/api/invoices").data
    rows = mine["results"] if isinstance(mine, dict) else mine
    assert r.data["invoice"]["code"] in [i["code"] for i in rows]


def test_shop_rules(pay_at_booking, api, tess, cindy, jb, svc):
    from catalog.models import Product
    assert api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": []}, format="json").status_code == 400
    assert api(tess).post("/api/shop/checkout", {"items": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk}]}, format="json").status_code == 400
    bad = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 50}]}, format="json")
    assert bad.status_code == 400
    back = Product.objects.filter(outlets=jb).first()
    Product.objects.filter(pk=back.pk).update(is_backbar=True)
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "PRODUCT", "item_id": back.pk}]}, format="json")
    assert r.status_code == 400
    assert api(cindy).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk}]}, format="json").status_code == 403


def test_hq_puts_products_and_outlets_in_the_app(api, owner, tess, jb, cindy):
    from catalog.models import Product
    from core.models import Outlet
    Product.objects.update(sold_in_eshop=False)
    Outlet.objects.filter(pk=jb.pk).update(visible_in_app=False)
    assert _rows(api(tess).get("/api/products")) == []
    assert jb.pk not in [o["id"] for o in _rows(api(tess).get("/api/outlets"))]
    assert api(cindy).post("/api/products/app-shop", {"on": True, "all": True}, format="json").status_code == 403
    r = api(owner).post("/api/products/app-shop", {"on": True, "all": True}, format="json")
    assert r.status_code == 200 and r.data["changed"] > 0
    shown = _rows(api(tess).get("/api/products"))
    assert shown and not Product.objects.filter(pk__in=[p["id"] for p in shown], is_backbar=True).exists()
    assert api(owner).patch(f"/api/outlets/{jb.pk}", {"visible_in_app": True}, format="json").status_code == 200
    assert jb.pk in [o["id"] for o in _rows(api(tess).get("/api/outlets"))]


def test_products_without_a_price_never_show_in_the_app(api, tess, jb):
    from catalog.models import Product
    p = Product.objects.filter(is_backbar=False, outlets=jb).first()
    Product.objects.filter(pk=p.pk).update(sold_in_eshop=True, normal_price=0, min_price=0, max_price=0, is_active=True)
    assert p.pk not in [x["id"] for x in _rows(api(tess).get("/api/products"))]
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "PRODUCT", "item_id": p.pk}]}, format="json")
    assert r.status_code == 400


@pytest.fixture(autouse=True)
def _app_prices_on(db, settings):
    """These tests cover the in-app shop with prices switched on (APP_PRODUCT_PRICES)."""
    settings.SEDUISANT = {**settings.SEDUISANT, "APP_PRODUCT_PRICES": True}
    from django.core.cache import cache
    cache.clear()
