"""Group-wide reports from the previous system (all outlets), with small synthetic files shaped like the real exports."""
import io
from decimal import Decimal

import pytest
from django.db.models import Count
from openpyxl import Workbook

from sales import legacy

NB = "\xa0"


def xlsx(title, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


LISTING_HEAD = ["Date", "Time", "Last Visit Date", "Last Visit Time", "Customer", "Membership #", "Contact #1",
                "Contact #2", "Identification", "Email", "Consultant", "Outlet", "Membership Type", "Occupation",
                "Birth Date", "Age", "Gender", "Race", "Religion", "Promotional Notifications", "VIP", "Deceased"]
JB = "(JB) SEDUISANT SKIN & BODYLINE SDN.BHD (758458-K)"
ZANTIC = "ZANTIC SDN.BHD (818759-A)"


def listing(*extra):
    rows = [LISTING_HEAD,
            ["01/12/2023", "15:17:15", "04/01/2024", "16:00:00", "(JBL762)LYE EE JING", "JBS230001", "+60127383652", "-",
             "870101015555", "lye@example.com", "JUNLYN JB", JB, "NO MEMBERSHIP", "-", "07/12/1987", "39", "Female",
             "CHINESE", "BUDDHISM", "Yes", "Yes", "No"],
            ["02/12/2023", "10:00:00", "-", "-", "SHARON CHING ( NG KWEI YU) (KJC181)", "ZHQ000370", "+60127383652",
             "-", "1", "-", "SYSTEM ADMIN", ZANTIC, "NO MEMBERSHIP", "-", "01/01/1970", "56", "Female", "-", "-", "Yes",
             "No", "No"]]
    return xlsx("Customer Demographics", rows + list(extra))


PENDING_HEAD = ["Date", "Time", "SO #", "Customer", "Membership #", "Contact #1", "Identification #", "Outlet",
                "Service Name", "Promo", "Type", "Purchased Qty", "Locked", "Blocked", "Redemption(s)", "Balance",
                "Company Owing", "Customer Owing"]


def pending():
    return xlsx(f"Pending{NB}Service{NB}Redemption", [
        PENDING_HEAD,
        # paid for 4 of 6 left: 4 usable, 2 locked until she pays
        ["18/12/2026", "12:42:51", "SO/1/000001", "(JBL762)LYE EE JING", "JBS230001", "+60127383652", "x", JB,
         "(GF-001) - GOLD FACIAL 黄金", "-", "FACIAL", 10, 0, 0, 4, 6, 1200, 400],
        # a free add-on: not in the owed report, nothing owing -> usable
        ["18/12/2026", "12:42:51", "SO/1/000001", "(JBL762)LYE EE JING", "JBS230001", "+60127383652", "x", JB,
         "(GF-001-F) - GOLD FACIAL (FOC)", "-", "FACIAL", 1, 0, 0, 0, 1, 0, 0],
        # someone not in the customer list
        ["17/12/2026", "20:20:36", "SO/1/000002", "NG LAY SHAN", "JBS260000237", "+60174408440", "x", ZANTIC,
         "(NEW-1) - BRAND NEW TREATMENT", "-", "BODY", 2, 0, 0, 0, 2, 300, 0],
        ["Total", None, None, None, None, None, None, None, None, None, None, 13, 0, 0, 4, 9, 1500, 400]])


def owed():
    head_cell = "(JBL762)LYE EE JING (JBS230001)\nContact 1# : +60127383652\nIdentification # : x"
    other = "NG LAY SHAN (JBS260000237)\nContact 1# : +60174408440"
    return xlsx(f"Service{NB}Owed{NB}to{NB}Customer", [
        ["Trans #", "SO Date", "SO Time", "Outlet", "Service", "Promo", "Owed Services Qty", "Owing Value (MYR)",
         "Customer Owing (MYR)", "Expired Owing (MYR)", "Status"],
        [head_cell] + [None] * 10,
        ["SO/1/000001", "28/03/2026", "20:17:20", JB, "(GF-001) - GOLD FACIAL 黄金", "-", "4", "800.00", "400.00", "-",
         "Active"],
        ["Total", None, None, None, None, None, "4.00", "800.00", "400.00", "0.00", None],
        [other] + [None] * 10,
        ["SO/1/000002", "17/12/2026", "20:20:36", ZANTIC, "(NEW-1) - BRAND NEW TREATMENT", "-", "2", "300.00", "0", "-",
         "Active"],
        ["Grand Total", None, None, None, None, None, "6.00", "1,100.00", "400.00", "0.00", None]])


SALES = xlsx("Sales Detailed", [
    ["Date", "Time", "SO #", "Type", "Outlet", "Customer", "Identification #", "Country of Origin", "Customer Phone",
     "Membership #", "Membership Type", "Gross", "Cancelled", "Nett", "Payment to Date", "Outstanding", "Sales Notes",
     "Sales Person", "Processed By"],
    ["Sales Detailed"], ["Report from beginning"], [None], ["Total Customers", "Total Records"], ["1", "2"],
    ["18/12/2026", "15:48:02", "SO/1/000001", "STORE", JB, "(JBL762)LYE EE JING", "870101015555", "MY", "+6012",
     "JBS230001", "NO MEMBERSHIP", 2400, 0, 2400, 2000, 400, None, "JUNLYN JB", "JUNLYN JB"],
    ["24/12/2011", "00:00:00", "SO/1/000000", "STORE", JB, "(JBL762)LYE EE JING", "870101015555", "MY", "+6012",
     "JBS230001", "NO MEMBERSHIP", 100, 0, 100, 100, 0, "old one", "ANITA JB", "SYSTEM ADMIN"],
    ["24/12/2012", "00:00:00", "SO/1/000009", "STORE", JB, "(JBL762)LYE EE JING", "870101015555", "MY", "+6012",
     "JBS230001", "NO MEMBERSHIP", 0, 3000, 0, 0, 0, None, "ANITA JB", "SYSTEM ADMIN"]])   # cancelled: Nett is 0

PAYMENTS = xlsx("Payment Detailed", [
    ["Date", "Time", "Invoice #", "SO #", "Paid Outlet", "Customer", "Membership #", "Paid", "Payment Mode",
     "Payment Type", "Approval Code", "Created By"],
    ["Payment Detailed"], ["31/10/2014"],     # a day-subtotal row: date only
    ["18/12/2026", "15:50:00", "IV/1/000001", "SO/1/000001", JB, "LYE", "JBS230001", 2000, "Cash", "", "123456",
     "JUNLYN JB"]])

APPTS = xlsx("Appointments Detailed", [
    ["Booking #", "Appointment Date", "Appointment Time", "Duration", "Outlet", "Room", "Customer Name", "Membership #",
     "Identification #", "SKU", "Service", "Value", "Assigned Employee", "Status"],
    ["BREF-1", "01/01/2099", "14:00:00", "02H:00M", JB + "\n(ROOM 2 @ 02:00 PM)", "ROOM 2", "LYE", "JBS230001", "x",
     "GF-001", "GOLD FACIAL", 120, "JUNLYN JB", "Pending"],
    ["BREF-0", "01/01/2024", "14:00:00", "01H:00M", JB, "ROOM 1", "LYE", "JBS230001", "x", "GF-001", "GOLD FACIAL",
     120, "JUNLYN JB", "Completed"],
    ["BREF-W", "01/01/2099", "15:00:00", "01H:00M", JB, "ROOM 1", "WALK IN", None, None, "GF-001", "GOLD FACIAL",
     120, "-", "Pending"]])

REDEMPTIONS = xlsx("Customer Redemption", [
    ["Date", "Time", "SO #", "SO Date", "SO Time", "Product SKU", "Product", "Promo", "Promo SKU", "Type",
     "Price / Item", "Discount / Item", "Quantity", "Total Discount", "Total Price", "Balance Quantity", "Processed By"],
    ["(JBL762)LYE EE JING [JBS230001]\nContact 1# : +60127383652\nIdentification # : 870101015555\n"] + [None] * 16,
    ["27/03/2026", "19:08:10", "SO/1/000001", "27/03/2026", "19:03:59", "GF-001", "GOLD FACIAL", "-", "-", "S (R)",
     "-", "-", "0", "-", "-", "-", "X"],
    ["27/03/2026", "19:09:10", "SO/1/000001", "27/03/2026", "19:03:59", "GF-001", "GOLD FACIAL", "-", "-", "S (R)",
     "120.00", "0.00", "1", "0.00", "120.00", "5", "JIA XUAN JB"]])

VOUCHERS = ("Customer Credit Voucher Balance\nReport from beginning\n\n"
            "Customer,Membership #,Contact,Total Credit Purchased to Date,Total Balance To Date,Total Balance (Expired),"
            "Upcoming Expiry\n(JBL762) LYE EE JING,JBS230001,+60127383652,\"10,400.00\",\"10,400.00\",0.00,-\n"
            ).encode()

PROMOS = ("Promo Listing by Outlet\nReport generated\n\n"
          "Outlet,Cash Price,BP Price,LP Price,Item,Item Price,Qty,Ratio Per Unit,Total Ratio\n"
          "PRM (PRM-111) (ANN241001) GOLD PKG - Group A,,,,,,,,\n"
          f"{JB},\"2,988.00\",0.00,0.00,S(R) (GF-001) GOLD FACIAL,298.80,10,298.80,\"2,988.00\"\n"
          f"{JB},\"2,988.00\",0.00,0.00,S(F) (GF-001-F) GOLD FACIAL FOC,0.00,2,0.00,0.00\n"
          f"{JB},\"2,988.00\",0.00,0.00,P(R) (G-006) GIFT - DH MASK (BOX),0.00,1,0.00,0.00\n"
          f"\"{ZANTIC}\",\"2,888.00\",0.00,0.00,S(R) (GF-001) GOLD FACIAL,288.80,10,288.80,\"2,888.00\"\n"
          "Total,\"5,876.00\",0.00,0.00,,,,,\n"
          "PRM (KLPM-009) [KLANN24]  FR-01 - Group A,,,,,,,,\n"
          f"{JB},90.00,0.00,0.00,P(R) (G-007) SERUM,45.00,2,45.00,90.00\n").encode()

INVENTORY = ("Inventory Listing by Outlet\nReport from beginning\n\n"
             "Product,SKU,Type,Sellable,Barcode,Brand,Category,Cost Price,Selling Price,Stock Remaining,Stock Value,"
             "Enabled?\n"
             f"{JB},,,,,,,,,,,\n"
             "DH MASK (BOX),G-006,P (R),Yes,-,GISELE DELORME,FREE GIFT,0,0.00,12,0,Yes\n"
             "A.S NEEDLE 18%,PC-001,P (R),Yes,-,OFFICE,CABIN,0,0.00,3,0,No\n").encode()


def run(files, owner, dry=False):
    return legacy.run_many(files, owner, dry_run=dry)


def test_detects_group_reports():
    assert legacy.detect("a.xlsx", listing()) == "customer_listing"
    assert legacy.detect("a.xlsx", pending()) == "pending"           # sheet names use non-breaking spaces
    assert legacy.detect("a.xlsx", owed()) == "owed_xlsx"
    assert legacy.detect("a.xlsx", SALES) == "hist_sale"
    assert legacy.detect("a.csv", VOUCHERS) == "vouchers"
    assert legacy.detect("a.csv", PROMOS) == "promos"
    assert legacy.detect("a.csv", INVENTORY) == "inventory"


def test_customer_listing_keyed_by_membership(db, owner):
    from people.models import Client
    reps = run([("l.xlsx", listing())], owner)
    assert reps[0]["created"] == 2
    lye = Client.objects.get(membership_no="JBS230001")
    assert lye.user.name == "Lye Ee Jing" and lye.legacy_code == "JBL762" and lye.user.phone == "+60127383652"
    assert lye.tier == "VIP" and lye.gender == "Female" and str(lye.date_of_birth) == "1987-12-07"
    assert lye.home_outlet.code == "JB" and lye.legacy_consultant == "JUNLYN JB"
    sharon = Client.objects.get(membership_no="ZHQ000370")
    assert sharon.user.name == "Sharon Ching (Ng Kwei Yu)" and sharon.legacy_code == "KJC181"
    assert sharon.home_outlet.code == "ZHQ" and sharon.date_of_birth is None        # 01/01/1970 is a placeholder
    assert sharon.user.phone.startswith("~") and sharon.contact_phone == "+60127383652"   # shared number
    # never stored: IC, race, religion
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("select row_to_json(c)::text from people_client c where membership_no='JBS230001'")
        assert "870101015555" not in cur.fetchone()[0]
    # importing again updates, never duplicates
    reps = run([("l.xlsx", listing())], owner)
    assert reps[0]["created"] == 0 and reps[0]["updated"] == 2
    assert Client.objects.filter(membership_no="JBS230001").count() == 1


def test_balances_from_pending_and_owed(db, owner, api, hq):
    from people.models import Client, PackageBalance
    reps = run([("l.xlsx", listing()), ("p.xlsx", pending()), ("o.xlsx", owed())], owner)
    rep = next(r for r in reps if r["kind"] == "balances")
    assert rep["summary"]["matches_pending_report"] is True and rep["summary"]["pending_report_total"] == 9
    lye = Client.objects.get(membership_no="JBS230001")
    gold = PackageBalance.objects.get(client=lye, service__sku="GF-001")
    assert (gold.sessions_left, gold.sessions_locked, gold.value, gold.client_owing) == (4, 2, Decimal("800"), Decimal("400"))
    assert PackageBalance.objects.get(client=lye, service__sku="GF-001-F").sessions_left == 1
    ng = Client.objects.get(membership_no="JBS260000237")          # added from the report
    new = PackageBalance.objects.get(client=ng)
    assert new.sessions_left == 2 and not new.service.is_active and new.service.outlets.filter(code="ZHQ").exists()
    # once she pays, management releases the locked sessions
    r = api(hq).post(f"/api/clients/{lye.pk}/packages/{gold.pk}/adjust", {"sessions": 2, "reason": "Paid RM400"})
    assert r.status_code == 200, r.data
    gold.refresh_from_db()
    assert (gold.sessions_left, gold.sessions_locked, gold.sessions_total) == (6, 0, 6)
    # the CSV and Excel balance reports can't be mixed
    with pytest.raises(ValueError):
        run([("p.xlsx", pending()), ("v.csv", b"Service Value Owed to Customer\n")], owner)


def test_history_wallet_and_outstanding(db, owner, api, frontdesk):
    from people.models import Client, LegacyRecord
    files = [("l.xlsx", listing()), ("s.xlsx", SALES), ("pay.xlsx", PAYMENTS), ("a.xlsx", APPTS),
             ("r.xlsx", REDEMPTIONS), ("v.csv", VOUCHERS)]
    preview = run(files, owner, dry=True)
    assert next(r for r in preview if r["kind"] == "hist_sale")["created"] == 3      # counted...
    assert not LegacyRecord.objects.exists()                                          # ...but nothing written
    reps = run(files, owner)
    lye = Client.objects.get(membership_no="JBS230001")
    assert lye.outstanding == Decimal("400") and lye.legacy_total_sales == Decimal("2500")
    assert lye.wallet_balance == Decimal("10400")
    kinds = dict(LegacyRecord.objects.filter(client=lye).values_list("kind").annotate(n=Count("id")).order_by())
    assert kinds == {"SALE": 3, "PAYMENT": 1, "APPOINTMENT": 2, "REDEMPTION": 1}
    assert LegacyRecord.objects.get(reference="SO/1/000009").status == "Cancelled"
    pay = LegacyRecord.objects.get(kind="PAYMENT")
    assert pay.description == "Cash for SO/1/000001" and "Approval Code" not in pay.data
    appt_rep = next(r for r in reps if r["kind"] == "hist_appointment")
    assert appt_rep["summary"]["upcoming"] == 1 and appt_rep["skipped"] == 1        # the walk-in has no client
    # re-importing replaces, never duplicates
    run([("s.xlsx", SALES)], owner)
    assert LegacyRecord.objects.filter(kind="SALE").count() == 3
    # front desk sees the history and the old system's upcoming bookings for her outlet
    lye.home_outlet = frontdesk.outlet
    lye.save()
    h = api(frontdesk).get(f"/api/clients/{lye.pk}/history?kind=SALE").data
    assert h["counts"]["SALE"] == 3 and h["results"][0]["reference"] == "SO/1/000001"
    up = api(frontdesk).get("/api/legacy-bookings").data
    assert [b["reference"] for b in up] == ["BREF-1"] and up[0]["client_name"] == "Lye Ee Jing"


def test_promos_become_packages_with_extras(db, owner, frontdesk):
    from catalog.models import Package, Product, Service, Stock
    from people.models import Client, PackageBalance
    from sales import services
    from sales.models import ProductOwed
    Service.objects.filter(sku__in=["GF-001", "GF-001-F"]).delete()
    run([("l.xlsx", listing()), ("i.csv", INVENTORY)], owner)
    assert Stock.objects.get(product__sku="G-006", outlet__code="JB").quantity == 12
    assert Product.objects.get(sku="PC-001").is_backbar
    reps = run([("p.csv", PROMOS)], owner)
    rep = reps[0]
    assert rep["created"] == 1 and rep["skipped"] == 1      # the product-only promo can't be a package
    pkg = Package.objects.get(sku="PRM-111-A")
    assert pkg.service.sku == "GF-001" and pkg.sessions == 10 and pkg.normal_price in (Decimal("2988"), Decimal("2888"))
    assert pkg.min_price == Decimal("2888") and set(pkg.outlets.values_list("code", flat=True)) == {"JB", "ZHQ"}
    assert {(e.service and e.service.sku, e.product and e.product.sku, e.quantity) for e in pkg.extras.all()} == \
        {("GF-001-F", None, 2), (None, "G-006", 1)}
    # selling the package gives her the free sessions and the gift too
    lye = Client.objects.get(membership_no="JBS230001")
    inv = services.create_invoice(outlet=frontdesk.outlet, client=lye, channel="POS", by=frontdesk, lines=[
        {"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": pkg.normal_price}])
    services.mark_paid(inv, "CASH", inv.total, by=frontdesk)
    assert PackageBalance.objects.get(client=lye, service__sku="GF-001").sessions_left == 10
    assert PackageBalance.objects.get(client=lye, service__sku="GF-001-F").sessions_left == 2
    assert ProductOwed.objects.get(client=lye, product__sku="G-006").quantity == 1
    # re-importing updates the same package
    assert run([("p.csv", PROMOS)], owner)[0]["updated"] == 1 and Package.objects.filter(sku="PRM-111-A").count() == 1


def test_upload_is_stored_in_db_and_removed(db, api, owner, django_capture_on_commit_callbacks):
    from sales.models import ImportFile, ImportJob
    b = io.BytesIO(listing())
    b.name = "Customer_Listing.xlsx"
    with django_capture_on_commit_callbacks(execute=True):
        r = api(owner).post("/api/imports", {"file": b, "dry_run": "0"}, format="multipart")
    assert r.status_code == 202
    j = api(owner).get(f"/api/imports/{r.data['id']}").data
    assert j["status"] == "DONE", j
    assert j["result"]["reports"][0]["label"] == "Customer Listing (all outlets)"
    assert not ImportFile.objects.exists() and ImportJob.objects.get(pk=j["id"]).files == []
