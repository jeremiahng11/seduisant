"""Inventory Listing (.xlsx) with MIN / NORMAL / MAXIMUM price columns."""
import io
from decimal import Decimal as D

import openpyxl
import pytest

from catalog.models import Product
from sales import legacy

pytestmark = pytest.mark.django_db
HEAD = ["Product", "SKU", "Type", "Sellable", "Barcode", "Brand", "Category", "Selling Price", "Enabled?",
        None, "MIN PRICE", "NORMAL SELLING PRICE", "MAXIMUM PRICE"]


def _file(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inventory_listing_report"
    ws.append(["Inventory Listing by Outlet"])
    ws.append(["Report from beginning"])
    ws.append([])
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    ws.append(["Total"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_price_list(hq):
    Product.objects.create(sku="OLD-1", name="Old", normal_price=50, min_price=50, max_price=50, is_active=True)
    Product.objects.create(sku="CX-1", name="Gone", normal_price=10, min_price=10, max_price=10, is_active=True, sold_in_eshop=True)
    raw = _file([
        ["Old renamed", "OLD-1", "P (R)", "Yes", "-", "DH", "RETAIL", 60, "Yes", None, 42, 60, 90],
        ["Cancelled", "CX-1", "P (R)", "Yes", "-", "OFFICE", "CABIN", 0, "No", None, "CANCEL", "CANCEL", "CANCEL"],
        ["No max", "NEW-1", "P (R)", "Yes", "123", "YW", "RETAIL", 155, "Yes", None, 155, 155, None],
        ["Gift", "G-1", "P (R)", "Yes", "-", "DH", "FREE GIFT", 0, "Yes", None, None, None, None],
        ["Off", "OFF-1", "P (R)", "Yes", "-", "DH", "RETAIL", 80, "No", None, 56, 80, 120],
    ])
    assert legacy.detect("Inventory_listing_report.xlsx", raw) == "price_list"
    rep = legacy.run_many([("Inventory_listing_report.xlsx", raw)], hq, dry_run=False)[0]
    assert rep["created"] == 3 and rep["updated"] == 2
    o = Product.objects.get(sku="OLD-1")
    assert (o.name, o.min_price, o.normal_price, o.max_price, o.brand) == ("Old renamed", D("42"), D("60"), D("90"), "DH")
    c = Product.objects.get(sku="CX-1")
    assert not c.is_active and not c.sold_in_eshop
    n = Product.objects.get(sku="NEW-1")
    assert (n.min_price, n.normal_price, n.max_price, n.barcode, n.sold_in_eshop) == (D("155"), D("155"), D("155"), "123", False)
    assert not Product.objects.get(sku="OFF-1").is_active
    assert Product.objects.get(sku="G-1").max_price == 0


def test_real_file_preview(hq):
    import os
    path = "/tmp/inv.xlsx"
    if not os.path.exists(path):
        pytest.skip("sample not present")
    raw = open(path, "rb").read()
    assert legacy.detect("x.xlsx", raw) == "price_list"
    rep = legacy.run_many([("x.xlsx", raw)], hq, dry_run=True)[0]
    print(rep["summary"], rep["created"], rep["updated"], rep["skipped"])
    for n in rep["notes"]:
        print("NOTE", n[:300])
    assert rep["created"] + rep["updated"] + rep["skipped"] == 198
