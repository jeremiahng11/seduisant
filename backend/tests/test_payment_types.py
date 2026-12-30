"""Payment types chosen on the invoice: card details, banks, split payments, switched-off types."""
from decimal import Decimal as D

import pytest

from sales.models import Bank, Invoice, InvoiceLine, PaymentType

pytestmark = pytest.mark.django_db


def _inv(outlet, client, total="300"):
    inv = Invoice.objects.create(code=f"INV-T{Invoice.objects.count()}", outlet=outlet, client=client, total=D(total), currency="MYR")
    InvoiceLine.objects.create(invoice=inv, item_type="CUSTOM", qty=1, unit_price=D(total), min_price=D(total), max_price=D(total),
                               description="Treatment")
    return inv


def test_seeded_and_listing(api, frontdesk, owner):
    names = {t["name"] for t in api(frontdesk).get("/api/payment-types").data}
    assert {"CASH", "CREDIT CARD", "MBB 12MTH", "TNGO"} <= names and "DCR 3MTH" not in names     # off
    assert "DCR 3MTH" in {t["name"] for t in api(owner).get("/api/payment-types", {"all": 1}).data}
    assert PaymentType.objects.get(name="MBB 12MTH").months == 12 and PaymentType.objects.get(name="MBB 12MTH").bank.name == "Maybank"
    assert api(frontdesk).patch(f"/api/payment-types/{PaymentType.objects.get(name='TNGO').pk}", {"active": False}, format="json").status_code == 403
    r = api(owner).post("/api/payment-types", {"name": "grab pay", "kind": "EWALLET"}, format="json")
    assert r.status_code == 201 and r.data["name"] == "GRAB PAY"
    assert api(owner).post("/api/banks", {"name": "Bank of China"}, format="json").status_code == 201


def test_card_needs_details_and_split(api, frontdesk, jb, tess):
    inv = _inv(jb, tess.client)
    cc, cash = PaymentType.objects.get(name="CREDIT CARD"), PaymentType.objects.get(name="CASH")
    pay = lambda body: api(frontdesk).post(f"/api/invoices/{inv.pk}/pay", body, format="json")  # noqa: E731
    r = pay({"payments": [{"payment_type": cc.pk, "amount": "300"}]})
    assert r.status_code == 400 and r.data["code"] == "card_type"
    r = pay({"payments": [{"payment_type": cc.pk, "amount": "300", "card_type": "VISA"}]})
    assert r.data["code"] == "bank_required"
    # part cash, part card with a bank typed in by hand
    r = pay({"payments": [{"payment_type": cash.pk, "amount": "100"},
                          {"payment_type": cc.pk, "amount": "200", "card_type": "MASTER", "bank_name": "Bank of China",
                           "ref": "888888", "approval_code": "A1B2"}]})
    assert r.status_code == 200, r.data
    assert r.data["status"] == "PAID" and len(r.data["payments"]) == 2
    card = next(p for p in r.data["payments"] if p["method"] == "CREDIT CARD")
    assert "Mastercard" in card["details"] and "Bank of China" in card["details"] and "888888" in card["details"]


def test_instalment_type_defaults_bank_and_switched_off_refused(api, frontdesk, jb, tess):
    inv = _inv(jb, tess.client)
    mbb = PaymentType.objects.get(name="MBB 12MTH")
    r = api(frontdesk).post(f"/api/invoices/{inv.pk}/pay", {"payments": [{"payment_type": mbb.pk, "amount": "300", "card_type": "VISA"}]}, format="json")
    assert r.status_code == 200, r.data
    from sales.models import Payment
    p = Payment.objects.get(invoice=inv)
    assert p.bank == Bank.objects.get(name="Maybank") and p.method == "CARD"
    inv2 = _inv(jb, tess.client)
    off = PaymentType.objects.get(name="DCR 3MTH")
    r = api(frontdesk).post(f"/api/invoices/{inv2.pk}/pay", {"payments": [{"payment_type": off.pk, "amount": "300", "card_type": "VISA"}]}, format="json")
    assert r.status_code == 400 and r.data["code"] == "bad_method"
    # the old way still works (appointment / older screens)
    assert api(frontdesk).post(f"/api/invoices/{inv2.pk}/pay", {"method": "CASH", "amount": "300"}, format="json").status_code == 200


def test_split_old_system_balance(api, frontdesk, tess):
    c = tess.client
    type(c).objects.filter(pk=c.pk).update(outstanding=D("1488"))
    cc, cash = PaymentType.objects.get(name="CREDIT CARD"), PaymentType.objects.get(name="CASH")
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"payments": [
        {"payment_type": cash.pk, "amount": "200"},
        {"payment_type": cc.pk, "amount": "300", "card_type": "VISA", "bank": Bank.objects.get(name="CIMB Bank").pk}]}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["outstanding"] == "988.00"
    inv = Invoice.objects.get(pk=r.data["invoice_id"])
    assert inv.total == D("500") and inv.payments.count() == 2 and inv.payment_method == "MIXED"
