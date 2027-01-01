"""Turning what staff picked on the payment form (payment type, card details, bank…) into Payment fields."""
from decimal import Decimal

from core.errors import BusinessError

LEGACY = ("CARD", "CASH", "DUITNOW", "EWALLET", "FPX", "WALLET", "DEPOSIT", "BANK", "CHEQUE", "BNPL", "OTHER")


def fields(item):
    """{payment_type | method, amount, card_type?, bank?, bank_name?, ref?, approval_code?, remarks?}
    → (amount, {Payment fields}). Card payments need the card type and bank; a bank can be typed if not listed."""
    from sales.models import Bank, Payment, PaymentType
    try:
        amount = Decimal(str(item.get("amount"))).quantize(Decimal("0.01"))
    except Exception:
        raise BusinessError("bad_amount", "Enter the amount received")
    if amount <= 0:
        raise BusinessError("bad_amount", "Enter the amount received")
    out = {"provider_ref": str(item.get("ref") or item.get("trace_no") or "").strip()[:80],
           "approval_code": str(item.get("approval_code") or "").strip()[:20],
           "remarks": str(item.get("remarks") or "").strip()[:200]}
    pt_id = item.get("payment_type")
    if pt_id:
        pt = PaymentType.objects.select_related("bank").filter(pk=pt_id).first()
        if pt is None or not pt.active:
            raise BusinessError("bad_method", "That payment type is switched off. Choose another.")
        out.update(payment_type=pt, method=pt.method)
        bank = Bank.objects.filter(pk=item["bank"]).first() if item.get("bank") else None
        typed = str(item.get("bank_name") or "").strip()[:80]
        if bank is None and pt.bank_id and not typed:
            bank = pt.bank
        if pt.card_details:
            ct = str(item.get("card_type") or "").upper()
            if ct not in Payment.CardType.values:
                raise BusinessError("card_type", f"{pt.name}: choose the card type")
            if bank is None and not typed:
                raise BusinessError("bank_required", f"{pt.name}: choose the bank (or type it)")
            out["card_type"] = ct
        if pt.kind == "CHEQUE" and bank is None and not typed:
            raise BusinessError("bank_required", "Cheque: choose the bank (or type it)")
        if bank is not None or typed:
            out.update(bank=bank, bank_name=bank.name if bank else typed)
    else:
        method = str(item.get("method") or "CARD").upper()
        if method not in LEGACY:
            raise BusinessError("bad_method", "Choose how she paid")
        out["method"] = method
    return amount, out


def describe(p):
    """One line for receipts and history: 'MBB 12MTH · Visa · Maybank · trace 888888'."""
    bits = [p.label]
    if p.card_type:
        bits.append(p.get_card_type_display())
    if p.bank_name:
        bits.append(p.bank_name)
    if p.provider_ref:
        bits.append(("trace " if p.card_type else "ref ") + p.provider_ref)
    if p.approval_code:
        bits.append("approval " + p.approval_code)
    if p.remarks:
        bits.append(p.remarks)
    return " · ".join(bits)


# Methods that move a balance (wallet, deposit, package sessions): changing to or from them would change her balances,
# so they can't be corrected this way — refund and pay again instead.
BALANCE_METHODS = ("WALLET", "DEPOSIT", "PACKAGE", "FOC")
KEEP = ("method", "payment_type_id", "card_type", "bank_id", "bank_name", "provider_ref", "approval_code", "remarks")


def snapshot(p):
    return {k: (getattr(p, k) or "") if k not in ("payment_type_id", "bank_id") else getattr(p, k) for k in KEEP}


def amend(payment, item, reason, by):
    """Correct how a completed payment was made. item: the payment form fields (payment_type / method, card_type,
    bank, bank_name, ref, approval_code, remarks); the amount stays. Returns the PaymentAmendment."""
    from django.db import transaction
    from core import audit
    from sales.models import Invoice, Payment, PaymentAmendment
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise BusinessError("reason_required", "Enter the reason for the change")
    with transaction.atomic():
        p = Payment.objects.select_for_update(of=("self",)).select_related("invoice", "payment_type").get(pk=payment.pk)
        inv = p.invoice
        if inv.status == Invoice.Status.VOID:
            raise BusinessError("void", "This invoice was cancelled")
        if p.provider_ref.startswith("pi_"):
            raise BusinessError("online", "An online (Stripe) payment's method comes from Stripe and can't be changed")
        if p.method in BALANCE_METHODS:
            raise BusinessError("balance_method", f"A {p.label} payment can't be changed here: it used her balance. "
                                                  "Refund it and take the payment again.")
        _amount, new = fields({**item, "amount": p.amount})
        if new["method"] in BALANCE_METHODS:
            raise BusinessError("balance_method", "Wallet, deposit and package payments use her balance: refund and take "
                                                  "the payment again instead.")
        new.setdefault("card_type", "")
        new.setdefault("bank", None)
        new.setdefault("bank_name", "")
        new.setdefault("payment_type", None)
        before, before_label = snapshot(p), describe(p)
        for k, v in new.items():
            setattr(p, k, v)
        after = snapshot(p)
        if after == before:
            raise BusinessError("no_change", "That's how it was already paid")
        p.save(update_fields=["method", "payment_type", "card_type", "bank", "bank_name", "provider_ref", "approval_code",
                              "remarks"])
        methods = set(inv.payments.exclude(method="PACKAGE").values_list("method", flat=True))
        inv.payment_method = (methods.pop() if len(methods) == 1 else "MIXED")[:20]
        inv.save(update_fields=["payment_method"])
        a = PaymentAmendment.objects.create(payment=p, invoice=inv, before=before, after=after, before_label=before_label,
                                            after_label=describe(p), reason=reason[:300], by=by)
        audit.log("payment.method_change", actor=by, outlet=inv.outlet_id, entity="Payment", entity_id=p.pk,
                  before={"invoice": inv.code, "amount": str(p.amount), "payment": before_label, **before},
                  after={"payment": a.after_label, "reason": reason[:300], **after})
    return a
