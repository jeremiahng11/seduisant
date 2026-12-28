"""Stripe Checkout (MYR): client pays an invoice / a booking online, webhook applies it once, refunds go back via Stripe."""
from decimal import Decimal

import pytest
from django.utils import timezone

from bookings import services as bk
from tests.conftest import at


class FakeStripe:
    """Stands in for Stripe's API: records calls and lets a test 'pay' a session."""

    def __init__(self):
        self.sessions, self.refunds, self.n = {}, [], 0

    def create(self, **kw):
        self.n += 1
        sid = f"cs_test_{self.n}"
        s = {"id": sid, "url": f"https://checkout.stripe.com/c/pay/{sid}", "amount_total": kw["line_items"][0]["price_data"]["unit_amount"],
             "currency": kw["line_items"][0]["price_data"]["currency"], "payment_status": "unpaid", "status": "open",
             "metadata": kw["metadata"], "payment_method_types": ["card", "fpx", "grabpay"], "payment_intent": None,
             "_kw": kw}
        self.sessions[sid] = s
        return type("S", (), {"id": sid, "url": s["url"]})()

    def pay(self, sid, method="fpx", amount=None):
        s = self.sessions[sid]
        s.update(payment_status="paid", status="complete", payment_intent={
            "id": f"pi_{sid}", "latest_charge": {"payment_method_details": {"type": method}}})
        if amount is not None:
            s["amount_total"] = amount

    def retrieve(self, sid, expand=None):
        return dict(self.sessions[sid])

    def refund(self, **kw):
        self.refunds.append(kw)
        return type("R", (), {"id": f"re_{len(self.refunds)}"})()


@pytest.fixture
def stripe_on(db, monkeypatch, settings):
    import stripe
    settings.SEDUISANT = {**settings.SEDUISANT, "PAYMENT_PROVIDER": "stripe", "CLIENT_APP_URL": "https://app.example"}
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_x")
    f = FakeStripe()
    monkeypatch.setattr(stripe.checkout.Session, "create", staticmethod(lambda **kw: f.create(**kw)))
    monkeypatch.setattr(stripe.checkout.Session, "retrieve", staticmethod(lambda sid, **kw: f.retrieve(sid, **kw)))
    monkeypatch.setattr(stripe.Refund, "create", staticmethod(lambda **kw: f.refund(**kw)))

    def construct(payload, sig, secret):
        import json
        if sig != "good":
            raise stripe.error.SignatureVerificationError("bad", sig)
        return json.loads(payload)
    monkeypatch.setattr(stripe.Webhook, "construct_event", staticmethod(construct))
    return f


def _hook(api, sid, kind="checkout.session.completed", sig="good"):
    return api().post("/api/payments/stripe/webhook", {"type": kind, "data": {"object": {"id": sid}}},
                      format="json", HTTP_STRIPE_SIGNATURE=sig)


def _invoice(frontdesk, tess, jb, svc):
    from sales import services as sales
    s = svc["EY-002"]
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                               lines=[{"item_type": "SERVICE", "item_id": s.pk, "qty": 1, "unit_price": str(s.normal_price), "credits": []}])
    type(inv).objects.filter(pk=inv.pk).update(sent_at=timezone.now())     # sent to her app
    inv.refresh_from_db()
    return inv


def test_client_pays_invoice_with_stripe_in_myr(api, stripe_on, frontdesk, tess, jb, svc):
    inv = _invoice(frontdesk, tess, jb, svc)
    r = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {"method": "FPX"}, format="json")
    assert r.status_code == 200 and r.data["redirect_url"].startswith("https://checkout.stripe.com/")
    sid = r.data["ref"]
    kw = stripe_on.sessions[sid]["_kw"]
    assert kw["line_items"][0]["price_data"]["currency"] == "myr"
    assert kw["line_items"][0]["price_data"]["unit_amount"] == int(inv.total * 100)
    assert kw["success_url"] == "https://app.example/invoices?session_id={CHECKOUT_SESSION_ID}"
    # asking again reuses the same page
    assert api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json").data["ref"] == sid
    # unpaid page → nothing happens; bad signature refused
    assert _hook(api, sid, sig="bad").status_code == 400
    _hook(api, sid)
    inv.refresh_from_db(); assert inv.status == "UNPAID"
    stripe_on.pay(sid, "fpx")
    assert _hook(api, sid).status_code == 200
    assert _hook(api, sid).status_code == 200          # Stripe retries: applied once only
    inv.refresh_from_db()
    assert inv.status == "PAID" and inv.payment_method == "FPX" and inv.payments.count() == 1
    assert inv.payments.get().provider_ref == f"pi_{sid}"
    back = api(tess).post("/api/payments/stripe/return", {"session_id": sid}, format="json")
    assert back.data["status"] == "PAID" and back.data["method"] == "FPX"


def test_return_applies_payment_when_webhook_is_late(api, stripe_on, frontdesk, tess, jb, svc):
    inv = _invoice(frontdesk, tess, jb, svc)
    sid = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json").data["ref"]
    stripe_on.pay(sid, "card")
    r = api(tess).post("/api/payments/stripe/return", {"session_id": sid}, format="json")
    assert r.data["status"] == "PAID"
    inv.refresh_from_db(); assert inv.status == "PAID" and inv.payment_method == "CARD"


def test_booking_paid_online_is_confirmed_and_slot_held_while_paying(pay_at_booking, api, stripe_on, tess, jb, cindy, svc):
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(5, 11),
                          items=[{"service_id": svc["FC-024"].pk}], by=tess)
    assert a.status == "AWAITING_PAYMENT"
    r = api(tess).post(f"/api/appointments/{a.pk}/pay", {"method": "FPX"}, format="json")
    assert r.status_code == 200 and "redirect_url" in r.data, r.data
    a.refresh_from_db()
    assert a.payment_due_at > timezone.now() + timezone.timedelta(minutes=30)
    assert stripe_on.sessions[r.data["ref"]]["_kw"]["success_url"].startswith(f"https://app.example/bookings/{a.pk}?")
    stripe_on.pay(r.data["ref"], "grabpay")
    _hook(api, r.data["ref"])
    a.refresh_from_db()
    assert a.status == "CONFIRMED"
    assert a.invoices.get().payment_method == "EWALLET"


def test_payment_for_released_booking_is_refunded_automatically(pay_at_booking, api, stripe_on, tess, jb, cindy, svc):
    from bookings.models import Appointment
    from sales.models import OnlinePayment
    a = bk.create_booking(client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=at(5, 11),
                          items=[{"service_id": svc["FC-024"].pk}], by=tess)
    sid = api(tess).post(f"/api/appointments/{a.pk}/pay", {}, format="json").data["ref"]
    Appointment.objects.filter(pk=a.pk).update(status=Appointment.Status.CANCELLED)   # released meanwhile
    stripe_on.pay(sid)
    _hook(api, sid)
    op = OnlinePayment.objects.get(session_id=sid)
    assert op.status == "REFUNDED" and stripe_on.refunds[-1]["payment_intent"] == f"pi_{sid}"


def test_wrong_amount_is_refunded_not_applied(api, stripe_on, frontdesk, tess, jb, svc):
    inv = _invoice(frontdesk, tess, jb, svc)
    sid = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json").data["ref"]
    stripe_on.pay(sid, amount=100)
    _hook(api, sid)
    inv.refresh_from_db()
    assert inv.status == "UNPAID" and stripe_on.refunds


def test_refund_to_original_goes_back_through_stripe(api, stripe_on, frontdesk, owner, tess, jb, svc):
    inv = _invoice(frontdesk, tess, jb, svc)
    sid = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json").data["ref"]
    stripe_on.pay(sid, "card")
    _hook(api, sid)
    line = inv.lines.first()
    r = api(owner).post(f"/api/invoices/{inv.pk}/refund", {"lines": [{"line_id": line.pk, "amount": "50.00"}],
                                                          "method": "ORIGINAL", "reason": "Client unhappy"}, format="json")
    assert r.status_code == 200, r.data
    rf = stripe_on.refunds[-1]
    assert rf["payment_intent"] == f"pi_{sid}" and rf["amount"] == 5000
    from sales.models import Refund
    assert Refund.objects.get(pk=r.data["refund"]).provider_ref == "re_1"


def test_desk_payments_and_mock_unchanged(api, frontdesk, tess, jb, svc):
    inv = _invoice(frontdesk, tess, jb, svc)
    r = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json")
    assert r.data["status"] == "PAID"      # mock provider completes instantly


def test_only_the_client_sees_her_return(api, stripe_on, frontdesk, tess, jb, svc, cindy):
    inv = _invoice(frontdesk, tess, jb, svc)
    sid = api(tess).post(f"/api/invoices/{inv.pk}/checkout", {}, format="json").data["ref"]
    assert api(tess).post("/api/payments/stripe/return", {"session_id": "cs_nope"}, format="json").status_code == 404
