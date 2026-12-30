"""Stock in / out / transfer / adjust / treatment use, and stock leaving with sales."""
import pytest

from catalog.models import Product, Stock, StockMovement
from core.models import Outlet

pytestmark = pytest.mark.django_db


def _qty(p, o):
    s = Stock.objects.filter(product=p, outlet=o).first()
    return s.quantity if s else 0


def test_record_and_history(api, hq, manager, jb):
    p = Product.objects.filter(outlets=jb).first()
    other = Outlet.objects.exclude(pk=jb.pk).first()
    start = _qty(p, jb)
    m = api(manager)
    assert m.post("/api/stock/record", {"product": p.pk, "outlet": jb.pk, "kind": "IN", "qty": 10, "reference": "DO-1"},
                  format="json").status_code == 201
    assert m.post("/api/stock/record", {"product": p.pk, "outlet": jb.pk, "kind": "CONSUME", "qty": 2}, format="json").status_code == 201
    assert m.post("/api/stock/record", {"product": p.pk, "outlet": jb.pk, "kind": "OUT", "qty": 1}, format="json").status_code == 400  # reason
    assert m.post("/api/stock/record", {"product": p.pk, "outlet": jb.pk, "kind": "TRANSFER", "qty": 3, "to_outlet": other.pk},
                  format="json").status_code == 201
    assert _qty(p, jb) == start + 5 and _qty(p, other) >= 3
    r = m.post("/api/stock/record", {"product": p.pk, "outlet": jb.pk, "kind": "ADJUST", "count": start + 4, "note": "stock take"},
               format="json")
    assert r.status_code == 201 and r.data["movements"][0]["quantity"] == -1
    # managers only their own outlet
    assert m.post("/api/stock/record", {"product": p.pk, "outlet": other.pk, "kind": "IN", "qty": 1}, format="json").status_code == 403
    hist = m.get("/api/stock/movements", {"product": p.pk}).data
    assert {h["kind"] for h in hist} >= {"IN", "CONSUME", "TRANSFER_OUT", "ADJUST"}
    assert all(h["outlet"] == jb.pk for h in hist)
    assert api(hq).get("/api/stock/movements", {"product": p.pk}).data[0]["kind"]


def test_pos_sale_takes_stock(api, frontdesk, jb):
    p = Product.objects.filter(outlets=jb, is_active=True).first()
    start = _qty(p, jb)
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 2}]},
                              format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    assert _qty(p, jb) == start - 2
    assert StockMovement.objects.filter(product=p, outlet=jb, kind="SALE", quantity=-2).exists()
