"""Flexible pricing & minimum price control."""
from decimal import Decimal as D

import pytest

pytestmark = pytest.mark.django_db

from catalog.models import Product, PromoCampaign
from core.errors import BusinessError
from sales import services as sales
from sales.models import Invoice, InvoiceLine


@pytest.fixture
def mask(db):
    return Product.objects.get(sku="DH-MASK")


def test_7d_mmfu_range(svc, jb):
    s = svc["FC-024"]
    assert sales.check_price("SERVICE", s, "268", jb.pk) == InvoiceLine.PriceStatus.OK
    assert sales.check_price("SERVICE", s, "598", jb.pk) == InvoiceLine.PriceStatus.OK
    assert sales.check_price("SERVICE", s, "420", jb.pk) == InvoiceLine.PriceStatus.OK
    assert sales.check_price("SERVICE", s, "250", jb.pk) == InvoiceLine.PriceStatus.NEEDS_APPROVAL
    with pytest.raises(BusinessError) as e:
        sales.check_price("SERVICE", s, "600", jb.pk)
    assert e.value.code == "above_max"


def test_dh_mask_promo_only_inside_campaign(mask, jb):
    promo = PromoCampaign.objects.get(name__startswith="Year-end")
    assert sales.check_price("PRODUCT", mask, "148", jb.pk) == InvoiceLine.PriceStatus.OK
    assert sales.check_price("PRODUCT", mask, "68", jb.pk) == InvoiceLine.PriceStatus.NEEDS_APPROVAL
    assert sales.check_price("PRODUCT", mask, "68", jb.pk, promo) == InvoiceLine.PriceStatus.PROMO
    with pytest.raises(BusinessError):
        sales.check_price("PRODUCT", mask, "60", jb.pk, promo)


def test_unauthorised_promo_rejected(mask, jb):
    c = PromoCampaign.objects.create(name="Draft promo", starts="2026-01-01", ends="2030-01-01")
    c.items.create(product=mask, promo_price=D("68"))
    with pytest.raises(BusinessError) as e:
        sales.check_price("PRODUCT", mask, "68", jb.pk, c)
    assert e.value.code == "promo_not_live"


def test_below_minimum_blocks_payment_until_management_approves(mask, jb, frontdesk, hq, manager):
    inv = sales.create_invoice(outlet=jb, client=None, channel="POS", by=frontdesk, lines=[
        {"item_type": "PRODUCT", "item_id": mask.pk, "unit_price": "120", "reason": "Loyal client"}])
    assert inv.status == Invoice.Status.NEEDS_APPROVAL
    with pytest.raises(BusinessError):
        sales.mark_paid(inv, "CARD", inv.total)
    req = inv.lines.first().override
    with pytest.raises(Exception):
        sales.decide_price_override(req, manager, True)  # outlet manager is not management for pricing
    sales.decide_price_override(req, hq, True)
    inv.refresh_from_db()
    assert inv.status == Invoice.Status.UNPAID
    sales.mark_paid(inv, "CARD", inv.total)


def test_api_hides_min_max_from_clients(api, tess):
    r = api(tess).get("/api/services")
    row = r.json()["results"][0]
    assert "min_price" not in row and "max_price" not in row and "normal_price" in row
