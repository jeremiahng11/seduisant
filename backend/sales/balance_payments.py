"""Payments towards what a client still owes from the previous system: her general balance, or a package
she hadn't finished paying (its locked sessions unlock as she pays)."""
import math
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core import audit, currency
from core.errors import BusinessError
from core.models import Outlet
from people.models import Client, PackageBalance, SessionLedger
from sales.models import Invoice, InvoiceLine, LineCredit, Payment
from sales.services import new_code

METHODS = ("CARD", "CASH", "DUITNOW", "EWALLET", "FPX", "WALLET")


@transaction.atomic
def record(client, amount, method, by, *, balance_id=None, also_general=False, credit_staff=None, ref="", details=None,
           items=None, credits=None):
    """`items` pays it several ways at once (part cash, part card): [{payment_type, amount, card_type, bank, ...}]."""
    from sales import payment_types
    client = Client.objects.select_for_update().get(pk=client.pk)
    parsed = [payment_types.fields(it) for it in items] if items else \
        [payment_types.fields({**(details or {}), "method": method, "amount": amount, "ref": (details or {}).get("ref", ref)})]
    amount = sum((a for a, _ in parsed), Decimal("0"))
    method = parsed[0][1]["method"] if len(parsed) == 1 else "MIXED"
    bal = None
    if balance_id:
        bal = PackageBalance.objects.select_for_update(of=("self",)).select_related("package", "service").filter(
            pk=balance_id, client=client).first()
        if bal is None or bal.client_owing <= 0:
            raise BusinessError("nothing_owed", "Nothing is owed on that package")
        if amount > bal.client_owing:
            raise BusinessError("too_much", f"She owes {currency.fmt(bal.client_owing)} on this package")
    else:
        if client.outstanding <= 0:
            raise BusinessError("nothing_owed", "She doesn't owe anything from the previous system")
        if amount > client.outstanding:
            raise BusinessError("too_much", f"She owes {currency.fmt(client.outstanding)}")
    outlet = Outlet.objects.filter(pk=by.outlet_id).first() or client.home_outlet
    if outlet is None:
        raise BusinessError("outlet_required", "Set her home outlet first")
    what = (f"Payment towards {bal.package.name if bal.package else bal.service.name} (previous system)" if bal
            else "Payment towards balance from the previous system")
    inv = Invoice.objects.create(code=new_code("INV"), currency=currency.code(), outlet=outlet, client=client,
                                 channel=Invoice.Channel.POS, created_by=by, status=Invoice.Status.PAID,
                                 total=amount, paid_amount=amount, paid_at=timezone.now(), payment_method=method,
                                 sent_at=timezone.now(), notes=what[:500])
    line = InvoiceLine.objects.create(invoice=inv, item_type=InvoiceLine.ItemType.CUSTOM, qty=1, unit_price=amount,
                                      min_price=amount, max_price=amount, description=what[:200],
                                      package=bal.package if bal and bal.package_id else None,
                                      service=bal.service if bal and not bal.package_id else None, balance=bal)
    # who gets the sales credit: one person (100%) or a split, e.g. beautician 60% + consultant 40%
    split = credits if credits else ([(credit_staff, Decimal("100"))] if credit_staff is not None else [])
    for sp, share in split:
        LineCredit.objects.create(line=line, staff=sp, share=share)
    for a, f in parsed:
        Payment.objects.create(invoice=inv, amount=a, **f)
    before = {"outstanding": str(client.outstanding)}
    unlocked = 0
    if bal:
        before.update(package_owing=str(bal.client_owing), locked=bal.sessions_locked)
        owing_before = bal.client_owing
        if bal.sessions_locked:
            # unlock in proportion to what is now paid of what was owed
            unlocked = bal.sessions_locked if amount >= owing_before else \
                int(math.floor(bal.sessions_locked * amount / owing_before + Decimal("0.000001")))
        bal.client_owing = owing_before - amount
        if unlocked:
            bal.sessions_locked -= unlocked
            bal.sessions_left += unlocked
            SessionLedger.objects.create(balance=bal, delta=unlocked, kind=SessionLedger.Kind.PURCHASE, by=by)
        bal.save(update_fields=["client_owing", "sessions_locked", "sessions_left"])
        if also_general and client.outstanding > 0:
            client.outstanding = max(client.outstanding - amount, Decimal("0"))
    else:
        client.outstanding -= amount
    client.save(update_fields=["outstanding"])
    audit.log("client.balance_payment", actor=by, outlet=outlet, entity="Client", entity_id=client.pk, before=before,
              after={"invoice": inv.code, "amount": str(amount), "method": method, "package": bal.pk if bal else None,
                     "outstanding": str(client.outstanding), "package_owing": str(bal.client_owing) if bal else None,
                     "sessions_unlocked": unlocked, "credited_to": [{"staff": sp.pk, "share": str(sh)} for sp, sh in split]})
    from core.notify import notify
    notify(client.user, "invoice", "Payment received",
           f"{currency.fmt(amount)} · {what}. Receipt {inv.code}." + (f" {unlocked} session(s) unlocked." if unlocked else ""),
           invoice=inv.pk)
    return inv, bal, unlocked
