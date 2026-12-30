"""Total price, amount paid and payments for a client's package — shown wherever she still owes on it."""
from decimal import Decimal

ZERO = Decimal("0")


def _num(v):
    try:
        return Decimal(str(v).replace(",", "").replace("RM", "").strip())
    except Exception:
        return None


def summary(bal):
    from people.models import LegacyRecord
    from sales.models import InvoiceLine
    pays = [l for l in InvoiceLine.objects.filter(balance=bal, invoice__status="PAID").select_related("invoice")
            .order_by("invoice__paid_at")]
    payments = [{"at": l.invoice.paid_at, "amount": str(l.amount - l.refunded), "invoice": l.invoice.code,
                 "invoice_id": l.invoice_id, "method": l.invoice.payment_method} for l in pays]
    paid_here = sum((l.amount - l.refunded for l in pays), ZERO)
    total, source, old_order = None, None, None
    if bal.price is not None:
        total, source = bal.price, "set"
    elif bal.invoice_line_id and bal.invoice_line:
        total, source = bal.invoice_line.unit_price, "invoice"
    if bal.reference and bal.source != "purchase":
        rec = LegacyRecord.objects.filter(client_id=bal.client_id, kind="SALE", reference=bal.reference).first()
        if rec and rec.amount is not None:
            to_date, out = _num(rec.data.get("Payment to Date")), _num(rec.data.get("Outstanding"))
            old_order = {"reference": rec.reference, "at": rec.at, "total": str(rec.amount),
                         "paid": str(to_date) if to_date is not None else None,
                         "outstanding": str(out) if out is not None else None}
            # the order was this package alone when what it still owed then is what this package owed then
            if total is None and out is not None and abs(out - (bal.client_owing + paid_here)) < 1:
                total, source = rec.amount, "old_order"
    return {"total_price": str(total) if total is not None else None, "price_source": source,
            "paid": str(max(total - bal.client_owing, ZERO)) if total is not None else None,
            "paid_here": str(paid_here), "payments": payments, "old_order": old_order}
