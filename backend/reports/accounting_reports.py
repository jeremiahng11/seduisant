"""2. Accounting & payment reports (money actually received, by the day it was received)."""
from collections import defaultdict
from decimal import Decimal

from reports.base import Col, Table, local, money, pct, report
from sales.models import EInvoice, Invoice, Payment, Refund

Z = Decimal("0")
METHODS = [("CASH", "Cash"), ("CARD", "Card"), ("FPX", "FPX"), ("EWALLET", "E-wallet"), ("DUITNOW", "DuitNow"),
           ("BANK", "Bank transfer"), ("CHEQUE", "Cheque"), ("BNPL", "Pay later"), ("OTHER", "Other")]
NOT_MONEY = ("PACKAGE",)          # paid with a session the client already owns: no money changes hands


def payments(c):
    return Payment.objects.filter(at__gte=c.start, at__lt=c.end).filter(c.oq("invoice__outlet")) \
        .exclude(method__in=NOT_MONEY).select_related("invoice__outlet", "invoice__client__user", "payment_type")


def refunds_out(c):
    return Refund.objects.filter(at__gte=c.start, at__lt=c.end, method="ORIGINAL").filter(c.oq("invoice__outlet")) \
        .select_related("invoice__outlet")


def _collection(c, fmt, label):
    acc = defaultdict(lambda: defaultdict(lambda: Z))
    for p in payments(c):
        k = (local(p.at).strftime(fmt), p.invoice.outlet.name if c.by_outlet else "")
        acc[k][p.method] += p.amount
    for r in refunds_out(c):
        k = (local(r.at).strftime(fmt), r.invoice.outlet.name if c.by_outlet else "")
        acc[k]["REFUND"] += r.amount
    rows = []
    for (p, o), a in sorted(acc.items()):
        row = {"period": p, "outlet": o}
        for m, _ in METHODS:
            row[m] = a[m]
        row["collected"] = sum((a[m] for m, _ in METHODS), Z)
        row["WALLET"] = a["WALLET"]
        row["refunds"] = a["REFUND"]
        row["net"] = row["collected"] - a["REFUND"]
        rows.append(row)
    cols = [Col("period", label, "date" if fmt == "%Y-%m-%d" else "text")]
    if c.by_outlet:
        cols.append(Col("outlet", "Outlet"))
    cols += [Col(m, n, "money") for m, n in METHODS]
    cols += [Col("collected", "Collected", "money"), Col("refunds", "Refunds paid out", "money"),
             Col("net", "Net collected", "money"), Col("WALLET", "Paid from client wallet", "money")]
    return Table(cols, rows, notes=["Money received, by the day it was received. Payments from a client's wallet use "
                                    "money already collected, so they're shown separately and not in Collected. "
                                    "Refunds back to the client's wallet aren't money paid out."])


@report("daily_collection", "Accounting & payments", "Daily Collection Report", filters="drob")
def daily_collection(c):
    return _collection(c, "%Y-%m-%d", "Date")


@report("monthly_collection", "Accounting & payments", "Monthly Collection Report", filters="drob")
def monthly_collection(c):
    return _collection(c, "%Y-%m", "Month")


@report("payment_methods", "Accounting & payments", "Payment Method Breakdown Report", filters="drob")
def payment_methods(c):
    acc = defaultdict(lambda: {"n": 0, "amt": Z})
    names = dict(Payment.Method.choices)
    for p in payments(c):
        a = acc[(p.invoice.outlet.name if c.by_outlet else "", p.label)]
        a["n"] += 1
        a["amt"] += p.amount
    total = sum((a["amt"] for a in acc.values()), Z)
    rows = [{"outlet": o, "method": names.get(m, m), "count": a["n"], "amount": a["amt"], "share": pct(a["amt"], total)}
            for (o, m), a in sorted(acc.items(), key=lambda kv: (kv[0][0], -kv[1]["amt"]))]
    cols = ([Col("outlet", "Outlet")] if c.by_outlet else []) + [
        Col("method", "Method"), Col("count", "Payments", "int", True), Col("amount", "Amount", "money"),
        Col("share", "Share of total %", "pct")]
    return Table(cols, rows)


def _pay_type(p):
    """What kind of money it was, for reconciliation: card brand (Visa, Mastercard…), else Cash / DuitNow / Bank transfer…"""
    if p.card_type:
        return p.get_card_type_display()
    labels = {"CASH": "Cash", "DUITNOW": "DuitNow", "BANK": "Bank transfer", "EWALLET": "E-wallet", "FPX": "FPX",
              "CHEQUE": "Cheque", "BNPL": "Buy now pay later", "CARD": "Card", "WALLET": "Client wallet",
              "DEPOSIT": "Deposit used", "OTHER": "Other"}
    return labels.get(p.method, p.get_method_display())


def _bank(p):
    """The bank: as chosen / typed at payment, else the bank the payment type belongs to (e.g. MBB 12MTH → Maybank)."""
    if p.bank_id and p.bank:
        return p.bank.name
    if p.bank_name:
        return p.bank_name
    pt = p.payment_type
    return pt.bank.name if pt is not None and pt.bank_id and pt.bank else ""


@report("invoice_listing", "Accounting & payments", "Invoice & Receipt Listing", filters="droc",
        desc="Every invoice issued in the period, with its payment (receipt) and e-Invoice.")
def invoice_listing(c):
    qs = Invoice.objects.filter(created_at__gte=c.start, created_at__lt=c.end).filter(c.oq()) \
        .select_related("outlet", "client__user", "client__consultant__user", "einvoice") \
        .prefetch_related("payments__payment_type__bank", "payments__bank").order_by("created_at")
    if c.q:
        from django.db.models import Q
        qs = qs.filter(Q(code__icontains=c.q) | Q(client__code__icontains=c.q) | Q(client__user__name__icontains=c.q))
    rows = []
    for i in qs:
        pays = list(i.payments.all())
        rows.append({"code": i.code, "created": local(i.created_at), "outlet": i.outlet.name,
                     "client": f"{i.client.user.name} ({i.client.code})" if i.client else "Walk-in",
                     "channel": i.get_channel_display(), "status": i.get_status_display(), "total": i.total,
                     "paid": sum((p.amount for p in pays), Z), "paid_at": local(i.paid_at),
                     "method": ", ".join(sorted({p.label for p in pays})),
                     "consultant": (i.client.consultant.user.name if i.client and i.client.consultant else
                                    (i.client.legacy_consultant if i.client and getattr(i.client, "legacy_consultant", "") else "")),
                     "pay_type": ", ".join(dict.fromkeys(_pay_type(p) for p in pays if p.method != "PACKAGE")),
                     "bank": ", ".join(dict.fromkeys(b for b in (_bank(p) for p in pays) if b)),
                     "receipt": ", ".join(p.provider_ref for p in pays if p.provider_ref),
                     "refunded": i.refunded,
                     "einvoice": i.einvoice.get_status_display() if i.einvoice else ""})
    return Table([Col("code", "Invoice"), Col("created", "Issued", "datetime"), Col("outlet", "Outlet"), Col("client", "Client"),
                  Col("consultant", "Consultant"), Col("channel", "Channel"), Col("status", "Status"), Col("total", "Total", "money"),
                  Col("paid", "Paid", "money"), Col("paid_at", "Paid on", "datetime"), Col("method", "Method"),
                  Col("pay_type", "Payment type"), Col("bank", "Bank"), Col("receipt", "Payment ref"), Col("refunded", "Refunded", "money"), Col("einvoice", "e-Invoice")], rows)


@report("deposits_credit", "Accounting & payments", "Customer Deposit & Credit Balance Report", filters="roc",
        desc="Money clients hold with us (wallet / deposit / credit) and what they still owe, as of now.")
def deposits_credit(c):
    from django.db.models import Q

    from people.models import Client
    qs = Client.objects.filter(Q(wallet_balance__gt=0) | Q(outstanding__gt=0) | Q(wallet_balance__lt=0)) \
        .filter(c.oq("home_outlet")).select_related("user", "home_outlet").order_by("-wallet_balance")
    if c.q:
        qs = qs.filter(Q(code__icontains=c.q) | Q(user__name__icontains=c.q))
    rows = [{"code": cl.code, "client": cl.user.name, "outlet": getattr(cl.home_outlet, "name", ""),
             "wallet": cl.wallet_balance, "owing": cl.outstanding, "net": cl.wallet_balance - cl.outstanding} for cl in qs]
    return Table([Col("code", "Client code"), Col("client", "Client"), Col("outlet", "Home outlet"),
                  Col("wallet", "Deposit / credit held", "money"), Col("owing", "Client owes", "money"),
                  Col("net", "Net (held − owed)", "money")], rows,
                 notes=["A liability: wallet / deposit money is owed back to clients as treatments, products or refunds."])


@report("einvoice_status", "Accounting & payments", "E-Invoice Submission Status Report", filters="d",
        caps=("einvoice.manage", "einvoice.issue", "reports.group"), all_caps=("einvoice.manage", "reports.group"))
def einvoice_status(c):
    rows = []
    for e in EInvoice.objects.filter(created_at__gte=c.start, created_at__lt=c.end).order_by("created_at"):
        period = f"{e.period_start:%d %b} – {e.period_end:%d %b %Y}" if e.period_start and e.period_end else ""
        errs = "; ".join(str(x.get("message") if isinstance(x, dict) else x) for x in (e.errors or []))[:300]
        rows.append({"code": e.code, "kind": e.get_kind_display(), "period": period, "lines": e.line_count, "total": e.total,
                     "status": e.get_status_display(), "env": e.env, "submitted": local(e.submitted_at),
                     "validated": local(e.validated_at), "uuid": e.uuid, "errors": errs})
    pending = Invoice.objects.filter(status=Invoice.Status.PAID, einvoice__isnull=True, paid_at__lt=c.end).count()
    return Table([Col("code", "Document"), Col("kind", "Type"), Col("period", "Period"), Col("lines", "Sales in it", "int", True),
                  Col("total", "Total", "money"), Col("status", "Status"), Col("env", "Sandbox / production"),
                  Col("submitted", "Sent", "datetime"), Col("validated", "Validated", "datetime"), Col("uuid", "LHDN UUID"),
                  Col("errors", "Problems")], rows,
                 notes=[f"{pending} paid sales up to the end of the period are not in an e-Invoice yet (they go in the "
                        f"monthly consolidated e-Invoice)."])


@report("bank_reconciliation", "Accounting & payments", "Bank Reconciliation Report", filters="drob",
        desc="What should reach the bank each day, by payment method, with the payment references to tick off.")
def bank_reconciliation(c):
    acc = defaultdict(lambda: {"n": 0, "amt": Z, "ref": Z, "refs": []})
    names = dict(Payment.Method.choices)
    for p in payments(c).exclude(method="WALLET"):
        k = (local(p.at).date(), p.invoice.outlet.name if c.by_outlet else "", p.method + "|" + p.label)
        a = acc[k]
        a["n"] += 1
        a["amt"] += p.amount
        if p.provider_ref:
            a["refs"].append(p.provider_ref)
    for r in refunds_out(c).prefetch_related("invoice__payments"):
        m = next((p.method + "|" + p.label for p in r.invoice.payments.all() if p.method not in ("WALLET", "PACKAGE")), "CARD|Card")
        acc[(local(r.at).date(), r.invoice.outlet.name if c.by_outlet else "", m)]["ref"] += r.amount
    rows = []
    for (d, o, mk), a in sorted(acc.items()):
        m, lab = mk.split("|", 1)
        rows.append({"date": d, "outlet": o, "method": lab, "count": a["n"], "received": a["amt"],
                     "refunds": a["ref"], "expected": a["amt"] - a["ref"],
                     "deposit": "Cash to bank in" if m == "CASH" else ("Card / gateway settlement" if m in ("CARD", "FPX", "EWALLET", "BNPL") else
                                                                    "Cheque deposit" if m == "CHEQUE" else "Not money (voucher / points)" if m == "OTHER" else "Bank transfer"),
                     "refs": ", ".join(a["refs"][:40]) + (" …" if len(a["refs"]) > 40 else ""), "bank": None, "diff": None})
    cols = [Col("date", "Date", "date")] + ([Col("outlet", "Outlet")] if c.by_outlet else []) + [
        Col("method", "Method"), Col("deposit", "Reaches the bank as"), Col("count", "Payments", "int", True),
        Col("received", "Received", "money"), Col("refunds", "Refunded", "money"), Col("expected", "Expected in bank", "money"),
        Col("bank", "Bank statement (fill in)", "money", False), Col("diff", "Difference", "money", False),
        Col("refs", "Payment references")]
    return Table(cols, rows, notes=["Card / FPX / e-wallet payments arrive in the gateway's payout, usually a few days "
                                    "later and less the gateway's fees. Export to Excel and fill in the bank column."])
