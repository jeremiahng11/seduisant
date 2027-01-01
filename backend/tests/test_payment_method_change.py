from decimal import Decimal as D

import pytest

pytestmark = pytest.mark.django_db


def _sale(api, who, tess, jb, svc, method="CASH"):
    inv = api(who).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1,
         "credits": [{"staff_id": None, "share": 100}] if False else []}]}, format="json").data
    api(who).post(f"/api/invoices/{inv['id']}/pay", {"method": method, "amount": inv["total"]}, format="json")
    return api(who).get(f"/api/invoices/{inv['id']}").data


def test_change_payment_method(api, manager, frontdesk, accounts, tess, jb, svc):
    from core.models import AuditLog
    from sales.models import Invoice, Payment, PaymentType, PaymentAmendment
    inv = _sale(api, frontdesk, tess, jb, svc)
    pay = inv["payments"][0]
    url = f"/api/invoices/{inv['id']}/payments/{pay['id']}/method"
    card = PaymentType.objects.filter(active=True, kind="CARD").first() or PaymentType.objects.create(name="Credit card T", kind="CARD")
    body = {"payment_type": card.pk, "card_type": "VISA", "bank_name": "Maybank", "ref": "123456",
            "reason": "Keyed as cash; card slip shows Visa"}
    assert api(frontdesk).post(url, body, format="json").status_code == 403          # front desk: not by default
    assert api(manager).post(url, {**body, "reason": ""}, format="json").status_code == 400   # reason required
    r = api(manager).post(url, body, format="json")
    assert r.status_code == 200, r.data
    p = Payment.objects.get(pk=pay["id"])
    assert (p.method, p.card_type, p.bank_name, p.amount) == (card.method, "VISA", "Maybank", D(inv["total"]))
    i = Invoice.objects.get(pk=inv["id"])
    assert i.code == inv["code"] and i.total == D(inv["total"]) and i.payment_method == card.method
    a = PaymentAmendment.objects.get(payment=p)
    assert a.before["method"] == "CASH" and "Visa" in a.after_label and a.by == manager
    assert AuditLog.objects.filter(action="payment.method_change", entity_id=str(p.pk)).exists()
    h = api(accounts).get(f"/api/invoices/{inv['id']}/payment-changes").data
    assert h[0]["before"].startswith("Cash") and h[0]["reason"].startswith("Keyed")
    # accounts can change it too; same method = no change
    r = api(accounts).post(url, {"method": "DUITNOW", "reason": "It was DuitNow QR"}, format="json")
    assert r.status_code == 200 and Payment.objects.get(pk=p.pk).method == "DUITNOW"
    assert Payment.objects.get(pk=p.pk).card_type == "" and Payment.objects.get(pk=p.pk).bank_name == ""
    assert api(accounts).post(url, {"method": "DUITNOW", "reason": "again"}, format="json").status_code == 400
    # transactions report shows the new method
    rows = api(accounts).get("/api/transactions", {"q": inv["code"]}).json()["results"]
    assert any(x.get("method") in ("DUITNOW", "DuitNow") or "DUITNOW" in str(x) for x in rows)
    # balance methods can't be swapped in
    assert api(manager).post(url, {"method": "WALLET", "reason": "x x x"}, format="json").status_code == 400
