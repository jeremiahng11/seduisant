"""Old-system reports exported as CSV for a date range (e.g. 18–30 Dec): they update what's there instead of
replacing everything; balance reports must be 'from beginning'. Also: marking a no-show keeps her sessions."""
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from sales import legacy

pytestmark = pytest.mark.django_db

JB = "(JB) SEDUISANT SKIN & BODYLINE SDN.BHD (758458-K)"
PERIOD = '"Report from Friday, 18th December 2026 to Wednesday, 30th December 2026 generated on 31st December 2026 9:07:40 am"'
BEGIN = "Report from beginning generated on 18th December 2026 2:35:39 pm"
SALE_HEAD = ("Date,Time,SO #,Type,Outlet,Customer,Identification #,Country of Origin,Customer Phone,Membership #,"
             "Membership Type,Sub Total,Voucher,Discount,CW,CW Tax,Tax Value,Gross,Cancelled,CW Cancelled,Rounding,Nett,"
             "Payment to Date,Outstanding,Coverage Payor,Sales Notes,Sales Person,Processed By")


def sale_row(day, so, nett, paid, owing):
    return (f'{day},10:00:00,{so},STORE,"{JB}",(JBL762)LYE EE JING,1,MY,+60127383652,JBS230001,NO MEMBERSHIP,'
            f"{nett},0,0,0,0,0,{nett},0.00,0,0,{nett},{paid},{owing} (0%),-,-,ANN JB,ANN JB")


def sales(header_line, *rows):
    return ("\ufeffSales Detailed - (All Outlets)\n" + header_line + "\n\nTotal Customers,Total Records\n1,1\n\n"
            + SALE_HEAD + "\n" + "\n".join(rows) + "\n").encode()


PAY_HEAD = ("Date,Time,Invoice #,SO #,SO Date,SO Time,Type,Paid Outlet,Sales Outlet,Customer,Identification #,"
            "Country of Origin,Customer Phone,Membership #,First Payment?,Sales Person,Payment Allocation,Sales,Paid,"
            "Service,Product,Mix & Match,Others,Trace No,Payment Mode,Payment Type,Approval Code,Bank,Ref #,Remarks,"
            "Notes,Outstanding,Payee Origin,Created By")


def payments(*rows):
    body = [f'{d},12:00:00,{inv},{so},{so_day},09:00:00,STORE,"{JB}","{JB}",(JBL762)LYE EE JING,1,MY,+60127383652,'
            f"JBS230001,No,ANN,-,{amt},{amt},{amt},0,0,0,-,Cash,-,-,-,-,-,-,{left},SELF-PAID,ANN"
            for d, inv, so, so_day, amt, left in rows]
    return ("\ufeffPayment Detailed\n" + PERIOD + "\n\n" + PAY_HEAD + "\n" + "\n".join(body) + "\n").encode()


def redemptions(header_line, *rows):
    head = ("Date,Time,SO #,SO Date,SO Time,Product SKU,Product,Promo,Promo SKU,Type,Price / Item,Discount / Item,Qty,"
            "Total Discount,Total Price,Balance Qty,Payment,Owing,CW Payment,Redemption #,Batch #,Expiry,Cost,"
            "Delivery #,Processed By")
    lines = ["\ufeffCustomer Redemption", header_line, "", head, "(JBL762)LYE EE JING (JBS230001),,,,",
             "Contact 1#: +60127383652,,,,", "Identification #: 1,,,,", "Country: MALAYSIA,,,,"]
    for d, so in rows:
        lines.append(f"{d},14:00:00,{so},01/12/2026,10:00:00,FC-001,GOLD FACIAL,-,-,S (R),100,0,1,0,100,3,100,0,0,"
                     f"DOR-1,-,-,-,-,ANN JB")
    lines.append("Total,,,,,,,,,,,,1,0,100,,,,,,,,,,")
    return "\n".join(lines).encode()


def run(files, owner, dry=False):
    return {r["kind"]: r for r in legacy.run_many(files, owner, dry_run=dry)}


def test_csv_reports_are_recognised():
    assert legacy.detect("s.csv", sales(PERIOD)) == "hist_sale"
    assert legacy.detect("p.csv", payments()) == "hist_payment"
    assert legacy.detect("r.csv", redemptions(PERIOD)) == "hist_redemption"
    for title, kind in [("Customer Service Activity by Customer", "hist_treatment"), ("Appointments Detailed", "hist_appointment"),
                        ("Customer Manual Transactions", "hist_manual"), ("Customer Cash Wallet Balance", "cash_wallet"),
                        ("Customer Pending Product Redemption", "pending_products")]:
        assert legacy.detect("x.csv", f"\ufeff{title}\n{PERIOD}\n".encode()) == kind
    from sales.legacy_group import report_period
    assert str(report_period(sales(PERIOD))) == "(datetime.date(2026, 12, 18), datetime.date(2026, 12, 30))"
    assert report_period(sales(BEGIN)) is None


def test_period_report_keeps_older_history_and_reimports_cleanly(owner):
    from people.models import Client, LegacyRecord
    run([("s.csv", sales(BEGIN, sale_row("01/12/2026", "SO/1/000001", "1000.00", "600.00", "400.00"),
                         sale_row("18/12/2026", "SO/1/000002", "500.00", "500.00", "0.00")))], owner)
    run([("r.csv", redemptions(BEGIN, ("02/12/2026", "SO/1/000001"), ("18/12/2026", "SO/1/000001")))], owner)
    lye = Client.objects.get(membership_no="JBS230001")
    assert lye.outstanding == Decimal("400") and LegacyRecord.objects.filter(kind="SALE").count() == 2
    # 18–30 Dec: the 18 Dec sale was changed (part cancelled), one new sale, and 300 paid on the 1 Dec sale
    period = [("s.csv", sales(PERIOD, sale_row("18/12/2026", "SO/1/000002", "450.00", "450.00", "0.00"),
                              sale_row("20/12/2026", "SO/1/000003", "800.00", "500.00", "300.00"))),
              ("p.csv", payments(("21/12/2026", "IV/1/000010", "SO/1/000001", "01/12/2026", "300.00", "100.00"),
                                 ("20/12/2026", "IV/1/000011", "SO/1/000003", "20/12/2026", "500.00", "300.00"))),
              ("r.csv", redemptions(PERIOD, ("19/12/2026", "SO/1/000001"), ("22/12/2026", "SO/1/000001")))]
    preview = run(period, owner, dry=True)
    assert preview["hist_sale"]["created"] == 2 and LegacyRecord.objects.filter(kind="SALE").count() == 2
    for _ in range(2):                  # importing the same reports twice changes nothing more
        reps = run(period, owner)
        refs = sorted(LegacyRecord.objects.filter(kind="SALE").values_list("reference", "amount"))
        assert refs == [("SO/1/000001", Decimal("1000.00")), ("SO/1/000002", Decimal("450.00")),
                        ("SO/1/000003", Decimal("800.00"))]
        lye.refresh_from_db()
        # owed: 400 - 300 paid later on the 1 Dec sale + 300 on the new one
        assert (lye.legacy_total_sales, lye.outstanding) == (Decimal("2250.00"), Decimal("400.00"))
        assert lye.legacy_total_paid == Decimal("600") + Decimal("300") + Decimal("450") + Decimal("500")
        days = sorted(timezone.localtime(r.at).day for r in LegacyRecord.objects.filter(kind="REDEMPTION"))
        assert days == [2, 19, 22]      # 2 Dec kept, 18 Dec (inside the dates, not in the new report) gone
    assert any("older history was kept" in n for n in reps["hist_sale"]["notes"])


def test_balance_reports_must_be_from_beginning(owner):
    from people.models import PackageBalance
    before = PackageBalance.objects.count()
    owed = ("\ufeffService Value Owed to Customer\n" + PERIOD + "\n\nTrans #,SO Date,SO Time,Outlet,Service,Promo,"
            "Owed Services Qty,Owing Value,Customer Owing,Expired Owing,Status\n").encode()
    with pytest.raises(ValueError, match="from beginning"):
        run([("o.csv", owed)], owner)
    pend = f"\ufeffCustomer Pending Product Redemption\n{PERIOD}\n".encode()
    with pytest.raises(ValueError, match="from beginning"):
        run([("p.csv", pend)], owner)
    assert PackageBalance.objects.count() == before


def test_cash_wallet_adds_to_voucher_credit(owner):
    from people.models import Client
    vouchers = ("\ufeffCustomer Credit Voucher Balance\n" + PERIOD + "\n\nCustomer,Membership #,Contact,Total Credit "
                "Purchased to Date,Total Balance To Date,Total Balance (Expired),Upcoming Expiry\n"
                '(JBL762)LYE EE JING,JBS230001,+60127383652,"1,000.00",800.00,0.00,-\n').encode()
    cash = ("\ufeffCustomer Cash Wallet Balance\n" + PERIOD + "\n\nCustomer,Membership #,Contact #1,Contact #2,"
            "Identification #,Email Address,Address 1,Address 2,Address 3,Country,State,City,Postcode,Cash Wallet Balance\n"
            "(JBL762)LYE EE JING,JBS230001,+60127383652,-,1,-,-,-,-,MALAYSIA,-,-,-,50.00\n").encode()
    for _ in range(2):
        run([("v.csv", vouchers), ("c.csv", cash)], owner)
        c = Client.objects.get(membership_no="JBS230001")
        assert (c.wallet_balance, c.legacy_voucher_balance, c.legacy_cash_wallet) == (Decimal("850"), Decimal("800"), Decimal("50"))
    run([("c.csv", cash)], owner)
    c.refresh_from_db()
    assert c.wallet_balance == Decimal("850")


# ---------------------------------------------------------------- no-show
def _at(days, h, m):
    return timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=days), time(h, m))).isoformat()


def test_no_show_keeps_sessions(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    from bookings.models import Appointment
    from bookings.services import booked_sessions
    from core.models import AuditLog
    from people.models import PackageBalance
    s = svc["FC-024"]
    body = {"outlet": jb.pk, "client": tess.client.pk, "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 5}],
            "booking": {"therapist": cindy.staff_profile.pk, "start": _at(5, 10, 0), "end": _at(5, 11, 0)}}
    inv = api(frontdesk).post("/api/invoices", body, format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    a = Appointment.objects.get(pk=inv["appointment"])
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv["id"])
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/no-show", {}, format="json")
    assert r.status_code == 400 and r.data["code"] == "not_started"          # not before the start time
    Appointment.objects.filter(pk=a.pk).update(start=timezone.now() - timedelta(hours=2), end=timezone.now() - timedelta(hours=1))
    assert api(tess).post(f"/api/appointments/{a.pk}/no-show", {}, format="json").status_code in (403, 404)
    assert api(cindy).post(f"/api/appointments/{a.pk}/no-show", {}, format="json").status_code in (403, 404)
    assert booked_sessions(bal) == 1
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/no-show", {}, format="json")
    assert r.status_code == 200, r.data
    a.refresh_from_db()
    bal.refresh_from_db()
    assert a.status == "NO_SHOW" and bal.sessions_left == 5 and booked_sessions(bal) == 0
    assert AuditLog.objects.filter(action="booking.no_show", entity_id=str(a.pk)).exists()
    assert api(frontdesk).post(f"/api/appointments/{a.pk}/no-show", {}, format="json").status_code == 400


def test_cash_wallet_history_reports(db, owner):
    """Cash Wallet Sales and Payment using Cash Wallet import as history; the wallet balance isn't touched."""
    from people.models import Client, LegacyRecord
    from sales import legacy
    top = ("Cash Wallet Sales\nReport from beginning generated on 31st December 2026 8:30:38 pm\n\n"
           "Date,Time,Trans #,Type,Outlet,Customer,Identification #,Customer Phone,Membership #,Membership Type,Qty,"
           "Tax Name,Tax Rate (%),Tax Amount,Gross,Cancelled,Nett,Rounding,Payment to Date,Remarks,Sales Person,Processed By\n"
           "26/12/2026,19:18:53,SO/6/004131,STORE,(PC) SEDUISANT SKIN,WALLET TEST,031008101909,+60199810109,PCW0001,"
           "NO MEMBERSHIP,1,-,-,0.00,90.00,0.00,90.00,0.00,90.00,-,SHARON PC,SHARON PC\n").encode()
    use = ("Payment using Cash Wallet\nReport from beginning generated on 31st December 2026 8:30:51 pm\n\n"
           "Date,Time,SO #,Invoice #,Customer,Identification #,Customer Phone,Membership #,Sales Person,Remarks,Gross,Tax Amount,Nett\n"
           "30/12/2026,19:29:40,SO/3/006067,IV/3/005021,WALLET TEST,031008101909,+60199810109,PCW0001,JANE SJ,,100.00,0.00,100.00\n").encode()
    reps = legacy.run_many([("cash_wallet_sales.csv", top), ("payment_using_cash_wallet.csv", use)], owner, dry_run=False)
    assert [r["created"] for r in reps] == [1, 1], reps
    c = Client.objects.get(membership_no="PCW0001")
    t = LegacyRecord.objects.get(client=c, kind="WALLET_TOPUP")
    u = LegacyRecord.objects.get(client=c, kind="WALLET_USE")
    assert t.amount == 90 and t.outlet == "PC" and u.amount == 100 and u.reference == "SO/3/006067"
    assert "Identification #" not in t.data and "Identification #" not in u.data      # no IC numbers kept
    assert c.wallet_balance == 0
