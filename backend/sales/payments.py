"""Payment gateway adapter for clients paying online in the app.

PAYMENT_PROVIDER=mock   completes instantly (development / demo).
PAYMENT_PROVIDER=stripe Stripe Checkout in MYR: the client pays on Stripe's page (card, FPX online banking, GrabPay —
                        whichever are switched on in the Stripe dashboard), Stripe sends her back to the app, and the
                        webhook (or the app on return) applies the payment.
Environment: STRIPE_SECRET_KEY (sk_test_… / sk_live_…), STRIPE_WEBHOOK_SECRET (whsec_…), CLIENT_APP_URL.

checkout(obj, method) -> {"completed": True, "ref", "method"} (mock) or {"redirect_url", "ref"} (gateway)
"""
import logging
import os
import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.errors import BusinessError

log = logging.getLogger(__name__)
STRIPE_MIN_MINUTES = 30            # Stripe Checkout pages live at least 30 minutes


class MockProvider:
    name = "mock"

    def checkout(self, obj, method):
        """obj: an appointment or an invoice (anything with a code and an amount)."""
        return {"completed": True, "ref": f"MOCK-{secrets.token_hex(4).upper()}", "method": method}

    def refund(self, payment, amount, refund_id):
        return ""


def _stripe():
    import stripe
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    if not key:
        raise BusinessError("payments_not_connected", "Online payment isn't set up yet. Please pay at the outlet.")
    stripe.api_key = key
    stripe.max_network_retries = 2
    return stripe


def sen(amount):
    return int((Decimal(str(amount)) * 100).quantize(Decimal("1")))


def _kind(obj):
    return "appointment" if obj.__class__.__name__ == "Appointment" else "invoice"


class StripeProvider:
    name = "stripe"

    def checkout(self, obj, method):
        from sales.models import OnlinePayment
        stripe = _stripe()
        kind = _kind(obj)
        amount = obj.amount_due if kind == "appointment" else obj.total
        if amount <= 0:
            raise BusinessError("nothing_to_pay", "Nothing to pay")
        client = obj.client
        user = client.user if client else None
        now = timezone.now()
        # Reuse an open page for the same thing and amount instead of opening a second one.
        open_ = OnlinePayment.objects.filter(kind=kind, object_id=obj.pk, status=OnlinePayment.Status.OPEN,
                                             amount=amount, expires_at__gt=now + timedelta(minutes=3)).first()
        if open_ and open_.url:
            return {"redirect_url": open_.url, "ref": open_.session_id}
        expires = now + timedelta(minutes=STRIPE_MIN_MINUTES, seconds=30)
        if kind == "appointment":
            # Keep the slot for as long as the Stripe page is open, so a payment is never left without its booking.
            type(obj).objects.filter(pk=obj.pk).update(payment_due_at=expires + timedelta(minutes=2))
        app = settings.SEDUISANT["CLIENT_APP_URL"].rstrip("/")
        back = f"{app}/bookings/{obj.pk}" if kind == "appointment" else f"{app}/invoices"
        meta = {"kind": kind, "object_id": str(obj.pk), "code": obj.code, "client": client.code if client else ""}
        params = dict(
            mode="payment",
            line_items=[{"quantity": 1, "price_data": {
                "currency": "myr", "unit_amount": sen(amount),
                "product_data": {"name": f"Séduisant · {obj.code}",
                                 "description": (f"Booking at {obj.outlet.name}" if kind == "appointment"
                                                 else f"Invoice {obj.code} · {obj.outlet.name}")[:300]}}}],
            client_reference_id=obj.code,
            metadata=meta,
            payment_intent_data={"metadata": meta, "description": f"Séduisant {obj.code}"},
            success_url=f"{back}?session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{back}?cancelled=1",
            expires_at=int(expires.timestamp()),
            locale="auto",
        )
        if user and user.email:
            params["customer_email"] = user.email
        try:
            s = stripe.checkout.Session.create(**params, idempotency_key=f"co-{kind}-{obj.pk}-{sen(amount)}-{secrets.token_hex(4)}")
        except stripe.error.StripeError as e:
            log.warning("stripe checkout failed: %s", e)
            raise BusinessError("payment_unavailable", "Online payment isn't available right now. Please try again.")
        OnlinePayment.objects.create(provider="stripe", session_id=s.id, kind=kind, object_id=obj.pk, code=obj.code,
                                     amount=amount, url=s.url or "", user=user, expires_at=expires)
        return {"redirect_url": s.url, "ref": s.id}

    def refund(self, payment, amount, refund_id):
        """Send money back to the card / bank / wallet the client paid with. Returns Stripe's refund id."""
        stripe = _stripe()
        try:
            r = stripe.Refund.create(payment_intent=payment.provider_ref, amount=sen(amount),
                                     metadata={"invoice": payment.invoice.code, "refund": str(refund_id)},
                                     idempotency_key=f"refund-{refund_id}")
        except stripe.error.StripeError as e:
            raise BusinessError("refund_failed", f"Stripe couldn't refund this payment: {getattr(e, 'user_message', None) or e}")
        return r.id


PROVIDERS = {"mock": MockProvider, "stripe": StripeProvider}


def provider():
    return PROVIDERS[settings.SEDUISANT["PAYMENT_PROVIDER"]]()


# ───────────────────────── applying a Stripe payment ─────────────────────────

METHOD_MAP = {"card": "CARD", "fpx": "FPX", "grabpay": "EWALLET", "alipay": "EWALLET", "wechat_pay": "EWALLET",
              "link": "CARD", "paynow": "DUITNOW"}


def plain(o):
    return o.to_dict() if hasattr(o, "to_dict") else o


def _method_of(session):
    pi = session.get("payment_intent")
    charge = pi.get("latest_charge") if isinstance(pi, dict) else None
    t = ((charge or {}).get("payment_method_details") or {}).get("type", "") if isinstance(charge, dict) else ""
    if not t:
        types = (session.get("payment_method_types") or ["card"])
        t = types[0] if len(types) == 1 else "card"
    return METHOD_MAP.get(t, "CARD")


def apply_session(session_id, *, session=None):
    """Apply a completed Stripe Checkout payment exactly once (webhook and the app's return both call this)."""
    from sales.models import OnlinePayment
    stripe = _stripe()
    session = plain(session) if session is not None else None
    if not isinstance(session, dict) or not isinstance(session.get("payment_intent"), dict):
        session = plain(stripe.checkout.Session.retrieve(session_id, expand=["payment_intent.latest_charge"]))
    with transaction.atomic():
        op = OnlinePayment.objects.select_for_update().filter(session_id=session_id).first()
        if op is None:
            log.warning("stripe session %s not ours", session_id)
            return None
        if op.status != OnlinePayment.Status.OPEN:
            return op
        if session.get("payment_status") != "paid":
            if session.get("status") == "expired":
                op.status = OnlinePayment.Status.EXPIRED
                op.save(update_fields=["status"])
            return op
        pi = session.get("payment_intent")
        pi_id = pi if isinstance(pi, str) else (pi or {}).get("id")
        paid = Decimal(session.get("amount_total") or 0) / 100
        method = _method_of(session)
        op.payment_intent, op.method, op.completed_at = pi_id or "", method, timezone.now()
        if paid != op.amount or (session.get("currency") or "myr").lower() != "myr":
            return _give_back(op, pi_id, paid, "The amount paid didn't match what was due")
        try:
            with transaction.atomic():
                _apply(op, method, pi_id)
        except BusinessError as e:
            return _give_back(op, pi_id, paid, e.detail)
        op.status = OnlinePayment.Status.PAID
        op.save()
        return op


def _apply(op, method, pi_id):
    from bookings import services as bookings
    from bookings.models import Appointment
    from sales import services as sales
    from sales.models import Invoice
    if op.kind == "appointment":
        appt = Appointment.objects.select_related("client__user").get(pk=op.object_id)
        if appt.status == Appointment.Status.AWAITING_PAYMENT and appt.payment_due_at and appt.payment_due_at < timezone.now():
            # Paid while Stripe's page was still open: give the hold the moment of payment.
            Appointment.objects.filter(pk=appt.pk).update(payment_due_at=timezone.now() + timedelta(minutes=1))
        bookings.pay_booking(appt, appt.client.user, method, pi_id)
    else:
        inv = Invoice.objects.select_related("client__user").get(pk=op.object_id)
        if inv.status == Invoice.Status.PAID:
            raise BusinessError("already_paid", "This invoice was already paid another way")
        sales.mark_paid(inv, method, inv.total, pi_id, by=inv.client.user if inv.client else None)


def _give_back(op, pi_id, paid, why):
    """Money arrived but can't be applied (booking released, invoice already paid…): refund it in full."""
    from core import audit
    from core.notify import notify
    from sales.models import OnlinePayment
    stripe = _stripe()
    try:
        stripe.Refund.create(payment_intent=pi_id, idempotency_key=f"giveback-{op.session_id}")
        op.status, op.note = OnlinePayment.Status.REFUNDED, f"Refunded automatically: {why}"[:300]
    except stripe.error.StripeError as e:
        op.status, op.note = OnlinePayment.Status.FAILED, f"Couldn't apply ({why}) and the automatic refund failed: {e}"[:300]
    op.save()
    audit.log("payment.online_refunded" if op.status == OnlinePayment.Status.REFUNDED else "payment.online_problem",
              actor=op.user, entity="OnlinePayment", entity_id=op.pk, after={"code": op.code, "amount": str(paid), "why": why})
    if op.user:
        notify(op.user, "refund", "Payment refunded",
               f"We couldn't apply your payment for {op.code} ({why}), so RM {paid:,.2f} is on its way back to you.")
    return op


def handle_event(event):
    """Stripe webhook events we act on."""
    event = plain(event)
    kind, obj = event.get("type", ""), (event.get("data") or {}).get("object") or {}
    if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        return apply_session(obj["id"])
    if kind in ("checkout.session.expired", "checkout.session.async_payment_failed"):
        from sales.models import OnlinePayment
        st = OnlinePayment.Status.EXPIRED if kind.endswith("expired") else OnlinePayment.Status.FAILED
        OnlinePayment.objects.filter(session_id=obj.get("id"), status=OnlinePayment.Status.OPEN).update(status=st)
    return None
