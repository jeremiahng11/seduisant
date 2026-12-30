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
