"""Deposit paid first (Deposit item) → used on her next invoice; the balance goes down so it can't be used twice."""
from decimal import Decimal as D

import pytest

from catalog.models import Service
from core.models import AuditLog
from people.models import Client
from sales.models import DepositEntry

pytestmark = pytest.mark.django_db


def _dep():
    return Service.objects.get(is_deposit=True)


def _new(api, who, jb, client, lines):
    return api(who).post("/api/invoices", {"outlet": jb.pk, "client": client.pk if client else None, "lines": lines}, format="json")


def test_deposit_paid_then_offset_on_the_next_invoice(api, frontdesk, hq, tess, jb, svc):
    c = tess.client
    dep = _dep()
    assert dep.sku == "DEPOSIT" and not dep.bookable_in_app
    # walk-in can't pay a deposit
    assert _new(api, frontdesk, jb, None, [{"item_type": "SERVICE", "item_id": dep.pk, "deposit_amount": "100"}]).data["code"] == "deposit_needs_client"
    r = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": dep.pk, "deposit_amount": "100", "qty": 3}])
    assert r.status_code == 201 and D(r.data["total"]) == D("100") and r.data["lines"][0]["qty"] == 1
    api(frontdesk).post(f"/api/invoices/{r.data['id']}/pay", {"method": "CASH", "amount": "100"}, format="json")
    c.refresh_from_db()
    assert c.deposit_balance == D("100")
    # next visit: RM 888 of treatments (here: whatever the course costs), RM 100 from the deposit, rest by card
    s = svc["FC-024"]
    inv = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]).data
    total = D(inv["total"])
    assert D(inv["client_deposit"]) == D("100")
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [
        {"method": "DEPOSIT", "amount": "100"}, {"method": "CASH", "amount": str(total - 100)}]}, format="json")
    assert r.status_code == 200 and r.data["status"] == "PAID", r.data
    c.refresh_from_db()
    assert c.deposit_balance == D("0")
    # can't be used twice
    inv2 = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]).data
    r = api(frontdesk).post(f"/api/invoices/{inv2['id']}/pay", {"payments": [{"method": "DEPOSIT", "amount": "100"},
                                                                              {"method": "CASH", "amount": str(D(inv2["total"]) - 100)}]}, format="json")
    assert r.status_code == 400 and r.data["code"] == "deposit_short"
    hist = api(frontdesk).get(f"/api/clients/{c.pk}/deposits").data
    assert hist["balance"] == "0.00" and [e["kind"] for e in hist["entries"]] == ["Used on an invoice", "Deposit paid"]
    assert AuditLog.objects.filter(action="deposit.used", entity_id=str(c.pk)).exists()
    # refunding the treatment invoice to the original method puts the deposit part back
    line = api(hq).get(f"/api/invoices/{inv['id']}").data["lines"][0]
    rf = api(hq).post(f"/api/invoices/{inv['id']}/refund", {"method": "ORIGINAL", "reason": "Changed her mind",
                                                            "lines": [{"line_id": line["id"], "amount": "100"}]}, format="json")
    assert rf.status_code in (200, 201), rf.data
    c.refresh_from_db()
    assert c.deposit_balance == D("100")


def test_refund_of_a_used_deposit_is_refused(api, frontdesk, hq, tess, jb, svc):
    c = tess.client
    r = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": _dep().pk, "deposit_amount": "50"}]).data
    api(frontdesk).post(f"/api/invoices/{r['id']}/pay", {"method": "CASH", "amount": "50"}, format="json")
    inv = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]).data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [{"method": "DEPOSIT", "amount": "50"},
                                                                         {"method": "CASH", "amount": str(D(inv["total"]) - 50)}]}, format="json")
    line = api(hq).get(f"/api/invoices/{r['id']}").data["lines"][0]
    rf = api(hq).post(f"/api/invoices/{r['id']}/refund", {"method": "CASH", "reason": "x", "lines": [{"line_id": line["id"], "amount": "50"}]},
                      format="json")
    assert rf.status_code == 400 and rf.data["code"] == "deposit_short"
    assert DepositEntry.objects.filter(client=c).count() == 2


def test_deposit_earns_commission_when_used_not_twice(api, frontdesk, cindy, tess, jb, svc):
    from django.utils import timezone
    from compensation.services import credited_amounts
    from datetime import timedelta
    c, sp = tess.client, cindy.staff_profile
    d = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": _dep().pk, "deposit_amount": "100",
                                      "credits": [{"staff_id": sp.pk, "share": 100}]}]).data
    api(frontdesk).post(f"/api/invoices/{d['id']}/pay", {"method": "CASH", "amount": "100"}, format="json")
    inv = _new(api, frontdesk, jb, c, [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1,
                                        "credits": [{"staff_id": sp.pk, "share": 100}]}]).data
    total = D(inv["total"])
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [{"method": "DEPOSIT", "amount": "100"},
                                                                         {"method": "CASH", "amount": str(total - 100)}]}, format="json")
    now = timezone.now()
    got = sum((a for sid, l, a, w in credited_amounts(now - timedelta(hours=1), now + timedelta(hours=1), [sp.pk])), D("0"))
    assert got.quantize(D("0.01")) == total          # the treatment's full price, the deposit not counted again
