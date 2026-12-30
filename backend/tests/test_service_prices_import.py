"""Service Listing (.xlsx) with MIN PRICE / PRICE (show in system) / SERVICE POINTS."""
import io
import os
from decimal import Decimal as D

import openpyxl
import pytest

from catalog.models import Service
from sales import legacy

pytestmark = pytest.mark.django_db


def _file(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Service_listing_report"
    ws.append(["Service Listing by Outlet"])
    ws.append(["Report from …"])
    ws.append([None] * 19 + ["MIN PRICE", "PRICE(show in system)", None, "SERCVICE POINTS"])
    ws.append(["Service", "Type", "Category", "SKU", "Duration", "Incentive Type", "Incentive Payout", "Cash Price"] + [None] * 15)
    ws.append([])
    for r in rows:
        ws.append(r + [None] * (23 - len(r)) if len(r) < 23 else r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def row(name, typ, cat, sku, mn, price, note, sp):
    return [name, typ, cat, sku, "1 Hour(s) 30 Minute(s)", "Positions", "", "x"] + [None] * 11 + [mn, price, note, sp]


def test_service_price_list(hq, svc):
    s = svc["FC-024"]
    raw = _file([row("7D MMFU TREATMENT", "S(R)", "FACIAL", "FC-024", 288, 388, None, 0.025),
                 row("FB PELVIC", "S(R)", "FB PROMOTION", "FB-018", 88, 88, "FIX PRICE NO DISCOUNT", "RM10"),
                 row("GONE", "S(R)", "FACIAL", s.sku + "-X", 10, 20, "CANCEL", None)])
    assert legacy.detect("Service_listing_updated.xlsx", raw) == "service_prices"
    rep = legacy.run_many([("s.xlsx", raw)], hq, dry_run=False)[0]
    s.refresh_from_db()
    assert (s.min_price, s.normal_price, s.max_price) == (D("288"), D("388"), D("388"))
    assert (s.service_points, s.service_points_mode, s.points()) == (D("2.50"), "PCT", D("9.70"))
    fb = Service.objects.get(sku="FB-018")
    assert (fb.service_points, fb.service_points_mode, fb.max_discount, fb.duration_min) == (D("10"), "RM", D("0"), 90)
    assert rep["created"] == 1


def test_real_file_preview(hq):
    if not os.path.exists("/tmp/svc.xlsx"):
        pytest.skip("sample not present")
    raw = open("/tmp/svc.xlsx", "rb").read()
    assert legacy.detect("x.xlsx", raw) == "service_prices"
    rep = legacy.run_many([("x.xlsx", raw)], hq, dry_run=True)[0]
    print(rep["summary"], rep["problems"][:5])
    for n in rep["notes"]:
        print("NOTE", n[:400])
    assert rep["created"] + rep["updated"] + rep["skipped"] == 491
