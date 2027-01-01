import pytest

pytestmark = pytest.mark.django_db


def test_clients_see_products_without_prices(api, tess, hq, jb):
    from catalog.models import Product
    p = Product.objects.filter(is_active=True).first()
    p.sold_in_eshop = True if hasattr(p, "sold_in_eshop") else None
    p.save()
    p.outlets.add(jb)
    rows = api(tess).get("/api/products", {"outlet": jb.pk}).json()
    rows = rows.get("results", rows) if isinstance(rows, dict) else rows
    assert rows and all("normal_price" not in r and "combos" not in r for r in rows)
    assert api(tess).get("/api/shop/sets", {"outlet": jb.pk}).json() == []
    r = api(tess).post("/api/shop/checkout", {"outlet": jb.pk, "items": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 1}]},
                       format="json")
    assert r.status_code == 400 and r.json()["code"] == "shop_closed"
    assert api(tess).get("/api/config").json()["shop_prices"] is False
    # staff still see prices
    rows = api(hq).get("/api/products").json()
    rows = rows.get("results", rows) if isinstance(rows, dict) else rows
    assert "normal_price" in rows[0]
