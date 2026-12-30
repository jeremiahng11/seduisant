"""Paying off what a client owes from the previous system (general balance or a package), from her profile."""
from decimal import Decimal as D

import pytest

from people.models import PackageBalance

pytestmark = pytest.mark.django_db


def test_pay_general_balance(api, frontdesk, tess):
    c = tess.client
    type(c).objects.filter(pk=c.pk).update(outstanding=D("2100"))
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "500", "method": "CASH"}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["outstanding"] == "1600.00"
    assert api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "5000", "method": "CASH"}, format="json").status_code == 400
    from sales.models import Invoice
    inv = Invoice.objects.get(pk=r.data["invoice_id"])
    assert inv.status == "PAID" and inv.total == D("500") and inv.payments.get().method == "CASH"
    # it shows in her bills
    bills = api(frontdesk).get("/api/invoices", {"client": c.pk}).data
    rows = bills["results"] if isinstance(bills, dict) else bills
    assert inv.pk in [x["id"] for x in rows]


def test_pay_package_unlocks_sessions_and_commission(api, frontdesk, wendy, tess, svc):
    c = tess.client
    type(c).objects.filter(pk=c.pk).update(outstanding=D("800"))
    bal = PackageBalance.objects.create(client=c, service=svc["FC-024"], sessions_total=6, sessions_left=4, sessions_locked=2,
                                        client_owing=D("400"), value=D("800"), source="migration")
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "200", "method": "CARD", "balance": bal.pk,
                                                                     "also_general": True, "credit_staff": wendy.staff_profile.pk},
                            format="json")
    assert r.status_code == 201, r.data
    bal.refresh_from_db()
    assert (bal.client_owing, bal.sessions_locked, bal.sessions_left) == (D("200"), 1, 5) and r.data["unlocked"] == 1
    assert r.data["outstanding"] == "600.00"
    api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "200", "method": "CARD", "balance": bal.pk}, format="json")
    bal.refresh_from_db()
    assert (bal.client_owing, bal.sessions_locked, bal.sessions_left) == (D("0"), 0, 6)
    # the credited beautician's commission counts the money received
    from django.utils import timezone
    from compensation.services import compute_statement
    t = timezone.localdate()
    assert compute_statement(wendy.staff_profile, t.year, t.month, save=False)["monthly_sales"] >= D("200")


def test_owing_list(api, frontdesk, cindy, tess, svc):
    c = tess.client
    type(c).objects.filter(pk=c.pk).update(outstanding=D("300"))
    PackageBalance.objects.create(client=c, service=svc["FC-024"], sessions_total=4, sessions_left=2, sessions_locked=2,
                                  client_owing=D("150"), source="migration")
    r = api(frontdesk).get("/api/clients/owing").data
    row = next(x for x in r["rows"] if x["id"] == c.pk)
    assert row["outstanding"] == "300.00" and row["packages"][0]["client_owing"] == "150.00"
    assert D(r["general"]) >= D("300") and D(r["packages"]) >= D("150")
    assert c.pk in [x["id"] for x in api(frontdesk).get("/api/clients/owing", {"q": c.code}).data["rows"]]
    assert api(frontdesk).get("/api/clients/owing", {"q": "zz-nobody"}).data["rows"] == []


def test_package_total_and_paid(api, frontdesk, tess, svc):
    from django.utils import timezone
    from people.models import LegacyRecord
    c = tess.client
    bal = PackageBalance.objects.create(client=c, service=svc["FC-024"], sessions_total=10, sessions_left=6, sessions_locked=4,
                                        client_owing=D("1488"), source="migration", reference="SO-77")
    # the old sales order was this package alone: RM 3,000, RM 1,512 paid, RM 1,488 outstanding
    LegacyRecord.objects.create(client=c, kind="SALE", reference="SO-77", at=timezone.now(), amount=D("3000"),
                                data={"Payment to Date": "1,512.00", "Outstanding": "1,488.00"})
    m = lambda: next(p for p in api(frontdesk).get(f"/api/clients/{c.pk}/packages").data if p["id"] == bal.pk)["money"]  # noqa: E731
    assert (m()["total_price"], m()["paid"], m()["price_source"]) == ("3000.00", "1512.00", "old_order")
    api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "500", "method": "CASH", "balance": bal.pk}, format="json")
    got = m()
    assert (got["total_price"], got["paid"], got["paid_here"]) == ("3000.00", "2012.00", "500.00")
    assert got["payments"][0]["amount"] == "500.00"
    # staff can set the total when it isn't known; it can't be below what she owes
    url = f"/api/clients/{c.pk}/packages/{bal.pk}/price"
    assert api(frontdesk).post(url, {"price": "900"}, format="json").status_code == 400
    assert api(frontdesk).post(url, {"price": "3200"}, format="json").data["money"]["paid"] == "2212.00"
    assert m()["price_source"] == "set"


def test_history_detail_links_the_order(api, frontdesk, tess, svc):
    from django.utils import timezone
    from people.models import LegacyRecord
    c = tess.client
    sale = LegacyRecord.objects.create(client=c, kind="SALE", reference="SO-88", at=timezone.now(), amount=D("3000"),
                                       description="Sale", data={"Payment to Date": "1,512.00"})
    pay = LegacyRecord.objects.create(client=c, kind="PAYMENT", reference="OR-1", at=timezone.now(), amount=D("1512"),
                                      data={"Invoice #": "SO-88", "Payment Mode": "Card"})
    red = LegacyRecord.objects.create(client=c, kind="REDEMPTION", reference="RD-5", at=timezone.now(),
                                      data={"SO #": "SO-88"})
    LegacyRecord.objects.create(client=c, kind="PAYMENT", reference="OR-2", at=timezone.now(), data={"Invoice #": "SO-99"})
    bal = PackageBalance.objects.create(client=c, service=svc["FC-024"], sessions_total=10, sessions_left=6,
                                        client_owing=D("1488"), source="migration", reference="SO-88")
    d = api(frontdesk).get(f"/api/clients/{c.pk}/history/{sale.pk}").data
    assert {r["id"] for r in d["related"]} == {pay.pk, red.pk} and d["packages"][0]["id"] == bal.pk
    # from the payment, the sale it paid for and the package are found too
    d = api(frontdesk).get(f"/api/clients/{c.pk}/history/{pay.pk}").data
    assert sale.pk in {r["id"] for r in d["related"]} and d["packages"][0]["id"] == bal.pk
    h = api(frontdesk).get(f"/api/clients/{c.pk}/history", {"find": "SO-88"}).data
    assert {r["id"] for r in h["results"]} == {sale.pk, pay.pk, red.pk}


def test_old_consultant_names_match_staff(api, owner, cindy, tess, jb):
    from people.consultants import Matcher
    c = tess.client
    first = cindy.name.split()[0].upper()
    type(c).objects.filter(pk=c.pk).update(consultant=None, legacy_consultant=f"{first} {jb.code}")
    assert Matcher().match(f"{first} {jb.code}") == cindy.staff_profile
    d = api(owner).get(f"/api/clients/{c.pk}").data
    assert d["consultant_match"]["id"] == cindy.staff_profile.pk
    rows = api(owner).get("/api/clients/legacy-consultants").data
    row = next(r for r in rows if r["name"] == f"{first} {jb.code}")
    assert row["suggested"]["id"] == cindy.staff_profile.pk and row["clients"] >= 1
    r = api(owner).post("/api/clients/legacy-consultants", {"links": [{"name": row["name"], "staff_id": cindy.staff_profile.pk}]}, format="json")
    assert r.data["linked"] >= 1
    c.refresh_from_db()
    assert c.consultant == cindy.staff_profile
