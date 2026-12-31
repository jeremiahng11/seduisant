"""Deposits: the client pays a deposit (an invoice with the Deposit item); it goes into her deposit balance. On a later
invoice the deposit is used as a payment ("Deposit used"), and her balance goes down, so it can't be used twice.
Every change is kept in DepositEntry and the audit log."""
from decimal import Decimal

from django.db.models import Sum

from core import audit, currency
from core.errors import BusinessError


def _move(client_id, amount, kind, inv, by):
    from people.models import Client
    from sales.models import DepositEntry
    c = Client.objects.select_for_update().get(pk=client_id)
    if c.deposit_balance + amount < 0:
        raise BusinessError("deposit_short", f"Her deposit balance is {currency.fmt(c.deposit_balance)}",
                            extra={"deposit_balance": str(c.deposit_balance)})
    before = c.deposit_balance
    c.deposit_balance += amount
    c.save(update_fields=["deposit_balance"])
    DepositEntry.objects.create(client=c, kind=kind, amount=amount, balance_after=c.deposit_balance, invoice=inv, by=by)
    audit.log(f"deposit.{kind.lower()}", actor=by, outlet=inv.outlet_id if inv else None, entity="Client", entity_id=c.pk,
              before={"deposit": before}, after={"deposit": c.deposit_balance, "amount": amount,
                                                 "invoice": inv.code if inv else None})
    return c


def deposit_lines(inv):
    return [l for l in inv.lines.select_related("service") if l.item_type == "SERVICE" and l.service and l.service.is_deposit]


def credit_paid(inv, by):
    """The invoice is paid: its deposit lines go into her deposit balance (once)."""
    from sales.models import DepositEntry
    lines = deposit_lines(inv)
    if not lines or not inv.client_id or DepositEntry.objects.filter(invoice=inv, kind=DepositEntry.Kind.PAID).exists():
        return
    _move(inv.client_id, sum((l.amount for l in lines), Decimal("0")), DepositEntry.Kind.PAID, inv, by)


def use(inv, amount, by):
    """Pay (part of) an invoice from her deposit balance."""
    from sales.models import DepositEntry
    if not inv.client_id:
        raise BusinessError("deposit_no_client", "Choose the client on the invoice first: a walk-in has no deposit")
    if deposit_lines(inv):
        raise BusinessError("deposit_on_deposit", "A deposit can't be paid with a deposit")
    _move(inv.client_id, -amount, DepositEntry.Kind.USED, inv, by)


def refund_deposit_line(line, amount, by):
    """Refunding the deposit itself: only what's still in her balance can go back."""
    from sales.models import DepositEntry
    _move(line.invoice.client_id, -amount, DepositEntry.Kind.REFUNDED, line.invoice, by)


def return_used(inv, amount, by):
    """An invoice paid with her deposit is refunded to the original method: that part goes back into her deposit."""
    from sales.models import DepositEntry, Payment
    used = inv.payments.filter(method=Payment.Method.DEPOSIT).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    back = min(amount, used)
    if back > 0:
        _move(inv.client_id, back, DepositEntry.Kind.RETURNED, inv, by)
    return back
