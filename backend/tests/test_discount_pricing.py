"""Staff sell at the maximum price and may give up to the allowed % off on an invoice."""
from decimal import Decimal as D

import pytest

from catalog.models import Product
from sales.models import Invoice

pytestmark = pytest.mark.django_db


@pytest.fixture
def limit45(db):
    from core.models import SystemSetting
    for k in ("SERVICE", "PACKAGE", "PRODUCT"):
        SystemSetting.objects.update_or_create(key=f"MAX_DISCOUNT_{k}", defaults={"value": "45"})
    from django.core.cache import cache
    cache.clear()


def test_default_is_no_discount(api, frontdesk, jb, svc):
    s = svc["FC-024"]
    assert api(frontdesk).get(f"/api/services/{s.pk}").data["discount_cap"] == "0"
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="1")
    assert r.status_code == 400 and "No discount" in r.data["detail"]
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk).status_code == 201


def _inv(client_api, outlet, item_type, item_id, **line):
    return client_api.post("/api/invoices", {"outlet": outlet.pk, "lines": [{"item_type": item_type, "item_id": item_id, "qty": 1, **line}]},
                           format="json")


def test_staff_see_only_max_price(api, cindy, hq, svc, limit45):
    s = svc["FC-024"]
    r = api(cindy).get(f"/api/services/{s.pk}")
    assert "normal_price" not in r.data and "min_price" not in r.data
    assert r.data["max_price"] == str(s.max_price) and r.data["discount_cap"] == "45"
    r = api(hq).get(f"/api/services/{s.pk}")
    assert "normal_price" in r.data and "min_price" in r.data


def test_discount_up_to_45_percent(api, frontdesk, jb, svc, limit45):
    s = svc["FC-024"]
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="45")
    assert r.status_code == 201, r.data
    line = r.data["lines"][0]
    assert D(line["unit_price"]) == (s.max_price * D("0.55")).quantize(D("0.01"))
    assert line["list_price"] == str(s.max_price) and D(line["discount_percent"]) == 45
    assert r.data["status"] == Invoice.Status.UNPAID and "min_price" not in line
    # no discount → full maximum price
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk)
    assert D(r.data["lines"][0]["unit_price"]) == s.max_price


def test_over_the_limit_is_refused_for_staff(api, frontdesk, jb, svc, limit45):
    r = _inv(api(frontdesk), jb, "SERVICE", svc["FC-024"].pk, discount_percent="46")
    assert r.status_code == 400 and r.data["code"] == "over_max_discount"
    # a price typed directly is checked the same way
    r = _inv(api(frontdesk), jb, "SERVICE", svc["FC-024"].pk, unit_price=str(svc["FC-024"].max_price * D("0.5")))
    assert r.status_code == 400 and r.data["code"] == "over_max_discount"


def test_hq_sets_limits_company_and_per_item(api, hq, frontdesk, jb, svc, limit45):
    assert api(frontdesk).put("/api/pricing/discounts", {"SERVICE": "60"}, format="json").status_code == 403
    r = api(hq).put("/api/pricing/discounts", {"SERVICE": "20", "PRODUCT": "10"}, format="json")
    assert r.status_code == 200 and r.data["SERVICE"] == "20" and r.data["PACKAGE"] == "45"
    s = svc["FC-024"]
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="25").status_code == 400
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="20").status_code == 201
    # an item's own limit beats the company limit
    assert api(hq).patch(f"/api/services/{s.pk}", {"max_discount": "30"}, format="json").status_code == 200
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="30").status_code == 201
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="pricing.discount_limits").exists()


def test_management_may_go_beyond(api, hq, jb, svc):
    r = _inv(api(hq), jb, "SERVICE", svc["FC-024"].pk, discount_percent="60")
    assert r.status_code == 201 and D(r.data["lines"][0]["discount_percent"]) == 60


def test_zero_limit_means_no_discount(api, hq, frontdesk, jb, svc):
    s = svc["FC-024"]
    assert api(hq).patch(f"/api/services/{s.pk}", {"max_discount": "0"}, format="json").status_code == 200
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="1")
    assert r.status_code == 400 and "No discount" in r.data["detail"]
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="0")
    assert r.status_code == 201 and r.data["lines"][0]["unit_price"] == str(s.max_price)
    assert api(hq).get(f"/api/services/{s.pk}").data["discount_cap"] == "0"


@pytest.fixture
def limit35(db):
    from core.models import SystemSetting
    for k in ("SERVICE", "PACKAGE", "PRODUCT"):
        SystemSetting.objects.update_or_create(key=f"MAX_DISCOUNT_{k}", defaults={"value": "35"})
    from django.core.cache import cache
    cache.clear()


def test_discount_in_ringgit_capped(api, frontdesk, jb, svc, limit35):
    s = svc["FC-024"]
    from catalog.models import Service
    Service.objects.filter(pk=s.pk).update(max_price=D("288"))
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_amount="80")
    assert r.status_code == 201, r.data
    line = r.data["lines"][0]
    assert line["unit_price"] == "208.00" and line["discount_amount"] == "80.00"
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_amount="120")          # 41.7% > 35%
    assert r.status_code == 400 and r.data["code"] == "over_max_discount"


def test_vouchers(api, owner, frontdesk, jb, svc, limit35):
    s = svc["FC-024"]
    from catalog.models import Service
    Service.objects.filter(pk=s.pk).update(max_price=D("400"))
    bday = api(owner).post("/api/vouchers", {"name": "Birthday voucher", "amount": "80", "scope": "ANY"}, format="json").data
    tv = api(owner).post("/api/vouchers", {"name": "Treatment voucher", "amount": "200", "up_to": True, "scope": "SERVICE"}, format="json").data
    assert api(frontdesk).post("/api/vouchers", {"name": "x", "amount": "1"}, format="json").status_code == 403
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, voucher_id=bday["id"])
    assert r.status_code == 201, r.data
    assert r.data["lines"][0]["unit_price"] == "320.00" and r.data["lines"][0]["voucher"] == bday["id"]
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, voucher_id=tv["id"], discount_amount="120")
    assert r.data["lines"][0]["unit_price"] == "280.00"
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, voucher_id=tv["id"], discount_amount="250").data["code"] == "voucher_too_much"
    # RM 200 off RM 400 is 50%: above the 35% limit
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, voucher_id=tv["id"], discount_amount="200").data["code"] == "over_max_discount"


def test_rounding_at_payment(api, frontdesk, jb, svc, limit35):
    s = svc["FC-024"]
    from catalog.models import Service
    Service.objects.filter(pk=s.pk).update(max_price=D("288"))
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="30.12")
    inv = r.data
    total = D(inv["total"])
    assert total == D("201.25")
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": "201.25", "rounding": "-0.05"}, format="json")
    assert r.status_code == 400                      # must pay the rounded amount
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": "201.20", "rounding": "-0.05"}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["status"] == "PAID" and r.data["total"] == "201.20" and r.data["rounding"] == "-0.05"


def test_fixed_voucher_limited_to_cap(api, owner, frontdesk, jb, svc, limit35):
    s = svc["FC-024"]
    from catalog.models import Service
    Service.objects.filter(pk=s.pk).update(max_price=D("100"))
    v = api(owner).post("/api/vouchers", {"name": "Birthday voucher", "amount": "80"}, format="json").data
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, voucher_id=v["id"])
    assert r.status_code == 201 and r.data["lines"][0]["unit_price"] == "65.00"      # 35% of RM 100


def test_markup_only_raises_the_price(api, frontdesk, jb, svc, limit45):
    from core.models import AuditLog
    s = svc["FC-024"]
    up = s.max_price + D("60")
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(up))
    assert r.status_code == 201, r.data
    line = r.data["lines"][0]
    assert D(line["unit_price"]) == up and D(line["list_price"]) == up and D(line["marked_up_from"]) == s.max_price
    assert D(line["discount_percent"]) == 0
    assert D(r.data["total"]) == up
    log = AuditLog.objects.filter(action="invoice.create", entity_id=str(r.data["id"])).get()
    assert D(str(log.after["lines"][0]["marked_up_from"])) == s.max_price
    # never lower than the price, and not together with a discount
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(s.max_price - 1))
    assert r.status_code == 400 and r.data["code"] == "markup_below_price"
    # a discount can be given on the marked-up price, within the same % limit
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(up), discount_percent="10")
    assert r.status_code == 201, r.data
    line = r.data["lines"][0]
    assert D(line["list_price"]) == up and D(line["marked_up_from"]) == s.max_price and D(line["discount_percent"]) == 10
    assert D(line["unit_price"]) == (up * D("0.9")).quantize(D("0.01"))
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(up), discount_amount="20")
    assert r.status_code == 201 and D(r.data["lines"][0]["unit_price"]) == up - 20
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(up), discount_percent="46")
    assert r.status_code == 400 and r.data["code"] == "over_max_discount"
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(s.max_price)).status_code == 201
    # without a mark-up, above the price is still refused
    assert _inv(api(frontdesk), jb, "SERVICE", s.pk, unit_price=str(up)).status_code == 400


def test_lines_show_usual_price_and_discount(api, frontdesk, jb, svc, limit45):
    s = svc["FC-024"]
    r = _inv(api(frontdesk), jb, "SERVICE", s.pk, discount_percent="10")
    l = r.data["lines"][0]
    assert D(l["usual_price"]) == s.max_price and D(l["discount_total"]) == s.max_price - D(l["unit_price"])
    # marked up: the usual price is the marked-up price
    up = s.max_price + 60
    l = _inv(api(frontdesk), jb, "SERVICE", s.pk, markup_price=str(up), discount_percent="10").data["lines"][0]
    assert D(l["usual_price"]) == up and D(l["discount_total"]) == up - D(l["unit_price"])
    l = _inv(api(frontdesk), jb, "SERVICE", s.pk).data["lines"][0]
    assert D(l["usual_price"]) == s.max_price and D(l["discount_total"]) == 0


def test_product_listed_price_is_its_normal_price(db):
    """Products: discounts and mark-ups work from the normal price (treatments and packages: the maximum price)."""
    from catalog.models import Product
    from sales.services import listed_price, _discounted_price, _markup_price
    from core.errors import BusinessError
    p = Product.objects.create(sku="P-NORM", name="Serum", min_price=D("50"), normal_price=D("100"), max_price=D("150"))
    assert listed_price(p) == D("100")
    price, pct, _ = _discounted_price("PRODUCT", p, {"discount_percent": "0"}, None)
    assert price == D("100.00") and pct == 0          # not the RM 150 maximum
    assert _markup_price(p, {"markup_price": "120"}) == D("120.00")
    with pytest.raises(BusinessError):
        _markup_price(p, {"markup_price": "99"})


def test_foc_items_go_on_the_invoice_at_rm0(api, frontdesk, jb, svc):
    """FOC (RM 0) items: allowed on an invoice; an invoice of only FOC items is complete with nothing to pay."""
    from catalog.models import Service
    base = svc["FC-024"]
    foc = Service.objects.create(sku="FC-024-F", name="7D MMFU TREATMENT (FOC)", category=base.category, duration_min=60,
                                 min_price=D("0"), normal_price=D("0"), max_price=D("0"))
    foc.outlets.set(base.outlets.all())
    r = _inv(api(frontdesk), jb, "SERVICE", foc.pk)
    assert r.status_code == 201, r.data
    inv = Invoice.objects.get(pk=r.data["id"])
    assert inv.total == 0 and inv.status == Invoice.Status.PAID and inv.payment_method == "FOC"
    both = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [
        {"item_type": "SERVICE", "item_id": foc.pk, "qty": 1}, {"item_type": "SERVICE", "item_id": base.pk, "qty": 1}]}, format="json")
    assert both.status_code == 201, both.data
    inv2 = Invoice.objects.get(pk=both.data["id"])
    assert inv2.status == Invoice.Status.UNPAID and inv2.total == base.max_price
    # a RM 0 item that isn't FOC still needs its price set
    plain = Service.objects.create(sku="FC-999", name="No price yet", category=base.category, duration_min=60,
                                   min_price=D("0"), normal_price=D("0"), max_price=D("0"))
    plain.outlets.set(base.outlets.all())
    assert _inv(api(frontdesk), jb, "SERVICE", plain.pk).status_code == 400
