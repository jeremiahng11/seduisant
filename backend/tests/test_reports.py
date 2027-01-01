"""Reports: every report runs and exports; who can see what."""
import io

import openpyxl
import pytest

from reports.base import REGISTRY
from reports import api as _api  # noqa: F401  registers the reports

pytestmark = pytest.mark.django_db


@pytest.fixture
def activity(api, frontdesk, jb, tess, svc):
    """A paid sale with a product, a refund-free invoice, some stock moves."""
    from catalog.models import Product
    from catalog import stock
    p = Product.objects.filter(outlets=jb, is_active=True).first()
    stock.move(p, jb, 20, stock.K.IN, frontdesk, reference="DO-9", unit_cost=10)
    stock.move(p, jb, -2, stock.K.CONSUME, frontdesk)
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "PRODUCT", "item_id": p.pk, "qty": 1, "credits": [{"staff_id": frontdesk.staff_profile.pk, "share": 100}]},
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]}, format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    return inv


def test_every_report_runs_and_exports(api, owner, activity):
    cat = api(owner).get("/api/reports").data
    keys = {r["key"] for r in cat["reports"]}
    assert keys == set(REGISTRY) and len(keys) >= 45
    for k in sorted(keys):
        r = api(owner).get(f"/api/reports/{k}", {"from": "2024-01-01", "to": "2030-12-31"})
        assert r.status_code == 200, (k, r.data)
        assert r.data["columns"], k
        x = api(owner).get(f"/api/reports/{k}/export", {"from": "2024-01-01", "to": "2030-12-31", "by_outlet": "1"})
        assert x.status_code == 200, (k, getattr(x, "data", None))
        wb = openpyxl.load_workbook(io.BytesIO(x.content))
        assert wb.active["A1"].value.endswith(REGISTRY[k].title), k
    daily = api(owner).get("/api/reports/daily_sales", {"from": "2024-01-01", "to": "2030-12-31"}).data
    assert float(daily["totals"]["net"]) == float(activity["total"])
    staff = api(owner).get("/api/reports/staff_sales", {"from": "2024-01-01", "to": "2030-12-31"}).data
    assert {r["staff"] for r in staff["rows"]} >= {"Not credited to anyone"}
    inv = api(owner).get("/api/reports/stock_in_out", {"from": "2024-01-01", "to": "2030-12-31"}).data
    assert {r["kind"] for r in inv["rows"]} >= {"Stock in (received)", "Sold / handed to client"}
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="report.export").count() == len(keys)


def test_access(api, manager, cindy, accounts, owner, jb, activity):
    # beautician: no reports
    assert api(cindy).get("/api/reports").data["reports"] == []
    assert api(cindy).get("/api/reports/daily_sales").status_code == 403
    # manager: her outlet only, even if she asks for another
    from core.models import Outlet
    other = Outlet.objects.exclude(pk=jb.pk).first()
    r = api(manager).get("/api/reports/outlet_sales", {"from": "2024-01-01", "to": "2030-12-31", "outlet": other.pk})
    assert r.status_code == 200 and r.data["rows"] == []
    r = api(manager).get("/api/reports/outlet_sales", {"from": "2024-01-01", "to": "2030-12-31"})
    assert {x["outlet"] for x in r.data["rows"]} <= {jb.name}
    keys = {x["key"] for x in api(manager).get("/api/reports").data["reports"]}
    assert "payroll" not in keys and "all_outlet_summary" not in keys and "daily_sales" in keys
    # accounts: group sales but no salary data unless in the Payroll group
    keys = {x["key"] for x in api(accounts).get("/api/reports").data["reports"]}
    assert "all_outlet_summary" in keys and "payroll" not in keys and "staff_commission" not in keys
    assert api(accounts).get("/api/reports/payroll").status_code == 403
    assert "payroll" in {x["key"] for x in api(owner).get("/api/reports").data["reports"]}


def test_region_filter(api, owner, jb, activity):
    from core.models import Outlet
    Outlet.objects.filter(pk=jb.pk).update(region="JB")
    r = api(owner).get("/api/reports/regional_summary", {"from": "2024-01-01", "to": "2030-12-31"}).data
    assert "Johor Bahru" in {x["region"] for x in r["rows"]}
    r = api(owner).get("/api/reports/outlet_sales", {"from": "2024-01-01", "to": "2030-12-31", "region": "KL"}).data
    assert jb.name not in {x["outlet"] for x in r["rows"]}


def test_invoice_listing_consultant_payment_type_bank(api, owner, frontdesk, tess, cindy, jb, svc):
    from people.models import Client
    from sales.models import Bank, Payment
    Client.objects.filter(pk=tess.client.pk).update(consultant=cindy.staff_profile)
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]}, format="json").data
    bank, _ = Bank.objects.get_or_create(name="Maybank")
    Payment.objects.create(invoice_id=inv["id"], method="CARD", amount=inv["total"], card_type="VISA", bank=bank, provider_ref="001844")
    r = api(owner).get("/api/reports/invoice_listing", {"q": inv["code"]})
    row = next(x for x in r.data["rows"] if x["code"] == inv["code"])
    assert row["consultant"] == cindy.name and row["pay_type"] == "Visa" and row["bank"] == "Maybank"
    assert [c["key"] for c in r.data["columns"]][4] == "consultant"
