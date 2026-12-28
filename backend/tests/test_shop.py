"""Client app shop: buy treatments, packages and products; then book with what she bought."""
from bookings import services as bk
from tests.conftest import at


def test_catalog_for_clients_hides_price_ranges(api, tess):
    for path in ("/api/services", "/api/packages", "/api/products"):
        r = api(tess).get(path)
        assert r.status_code == 200
        rows = r.data["results"] if isinstance(r.data, dict) else r.data
        assert rows and "min_price" not in rows[0] and "max_price" not in rows[0]


def test_buy_then_book_with_bought_treatment(api, tess, jb, cindy, svc):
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


def test_shop_rules(api, tess, cindy, jb, svc):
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
