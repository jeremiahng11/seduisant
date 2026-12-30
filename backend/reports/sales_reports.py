"""1. Sales reports (paid sales, by the day they were paid)."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Prefetch

from reports.base import Col, Table, local, money, pct, report
from sales.models import Invoice, InvoiceLine, LineCredit, Refund

BUCKET = {"SERVICE": "treatments", "PACKAGE": "packages", "PRODUCT": "products", "CUSTOM": "other"}
Z = Decimal("0")


def paid_invoices(c):
    return Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__gte=c.start, paid_at__lt=c.end).filter(c.oq())


def paid_lines(c):
    qs = InvoiceLine.objects.filter(invoice__in=paid_invoices(c)).select_related(
        "invoice__outlet", "invoice__client__user", "service", "package", "product", "combo")
    if c.staff:
        qs = qs.filter(credits__staff_id=c.staff).distinct()
    return qs


def _period_sales(c, fmt, label):
    acc = defaultdict(lambda: {"invoices": set(), "treatments": Z, "packages": Z, "products": Z, "other": Z,
                               "gross": Z, "refunded": Z})
    for l in paid_lines(c):
        when = local(l.invoice.paid_at)
        k = (when.strftime(fmt), l.invoice.outlet.name if c.by_outlet else "")
        a = acc[k]
        a["invoices"].add(l.invoice_id)
        net = l.amount - l.refunded
        a[BUCKET[l.item_type]] += net
        a["gross"] += l.amount
        a["refunded"] += l.refunded
    rows = []
    for (p, o), a in sorted(acc.items()):
        rows.append({"period": p, "outlet": o, "invoices": len(a["invoices"]), "treatments": a["treatments"],
                     "packages": a["packages"], "products": a["products"], "other": a["other"], "gross": a["gross"],
                     "refunded": a["refunded"], "net": a["gross"] - a["refunded"]})
    cols = [Col("period", label, "date" if fmt == "%Y-%m-%d" else "text")]
    if c.by_outlet:
        cols.append(Col("outlet", "Outlet"))
    cols += [Col("invoices", "Sales", "int", True), Col("treatments", "Treatments", "money"),
             Col("packages", "Packages", "money"), Col("products", "Products", "money"), Col("other", "Other", "money"),
             Col("gross", "Gross", "money"), Col("refunded", "Refunded", "money"), Col("net", "Net sales", "money")]
    return Table(cols, rows, notes=["Paid sales, by the day they were paid. Refunds are taken off the sale they belong to."])


@report("daily_sales", "Sales", "Daily Sales Report", filters="drosb")
def daily_sales(c):
    return _period_sales(c, "%Y-%m-%d", "Date")


@report("monthly_sales", "Sales", "Monthly Sales Report", filters="drosb")
def monthly_sales(c):
    return _period_sales(c, "%Y-%m", "Month")


@report("outlet_sales", "Sales", "Outlet Sales Report", filters="dro")
def outlet_sales(c):
    acc = defaultdict(lambda: {"inv": set(), "clients": set(), "gross": Z, "ref": Z, "app": Z})
    for l in paid_lines(c):
        o = l.invoice.outlet
        a = acc[(o.get_region_display() if o.region else "Not set", o.name)]
        a["inv"].add(l.invoice_id)
        if l.invoice.client_id:
            a["clients"].add(l.invoice.client_id)
        a["gross"] += l.amount
        a["ref"] += l.refunded
        if l.invoice.channel == "APP":
            a["app"] += l.amount - l.refunded
    rows = []
    for (reg, name), a in sorted(acc.items(), key=lambda kv: -(kv[1]["gross"] - kv[1]["ref"])):
        net = a["gross"] - a["ref"]
        rows.append({"region": reg, "outlet": name, "invoices": len(a["inv"]), "clients": len(a["clients"]),
                     "gross": a["gross"], "refunded": a["ref"], "net": net, "app": a["app"],
                     "avg": money(net / len(a["inv"])) if a["inv"] else Z})
    return Table([Col("region", "Region"), Col("outlet", "Outlet"), Col("invoices", "Sales", "int", True),
                  Col("clients", "Clients", "int", True), Col("gross", "Gross", "money"), Col("refunded", "Refunded", "money"),
                  Col("net", "Net sales", "money"), Col("app", "Of which app", "money"),
                  Col("avg", "Average sale", "money", False)], rows)


def staff_credits(c):
    """[(staff_id, name, outlet, line, share_amount)] for paid lines in range; uncredited lines go to None."""
    lines = paid_lines(c).prefetch_related(Prefetch("credits", queryset=LineCredit.objects.select_related("staff__user__outlet")))
    out = []
    for l in lines:
        net = l.amount - l.refunded
        creds = list(l.credits.all())
        if not creds:
            if not c.staff:
                out.append((None, "Not credited to anyone", l.invoice.outlet.name, l, net))
            continue
        for cr in creds:
            if c.staff and cr.staff_id != c.staff:
                continue
            u = cr.staff.user
            out.append((cr.staff_id, u.name, getattr(u.outlet, "name", "") or l.invoice.outlet.name, l,
                        money(net * cr.share / 100)))
    return out


@report("staff_sales", "Sales", "Staff Personal Sales Report", filters="dros",
        desc="Each person's share of what they're credited with on paid sales (split sales count by share).")
def staff_sales(c):
    acc = defaultdict(lambda: {"inv": set(), "treatments": Z, "packages": Z, "products": Z, "other": Z})
    for sid, name, outlet, l, amt in staff_credits(c):
        a = acc[(name, outlet)]
        a["inv"].add(l.invoice_id)
        a[BUCKET[l.item_type]] += amt
    from compensation.services import credited_amounts
    from people.models import StaffProfile
    got = defaultdict(lambda: Z)
    names = {sp.pk: (sp.user.name, getattr(sp.user.outlet, "name", "")) for sp in StaffProfile.objects.select_related("user__outlet")}
    for sid, line, amount, when in credited_amounts(c.start, c.end, [c.staff] if c.staff else None):
        if c.outlet_ids is not None and line.invoice.outlet_id not in c.outlet_ids:
            continue
        nm = names.get(sid)
        if nm:
            got[(nm[0], nm[1])] += amount
    keys = set(acc) | set(got)
    rows = [{"staff": n, "outlet": o, "invoices": len(acc[(n, o)]["inv"]) if (n, o) in acc else 0,
             "treatments": acc[(n, o)]["treatments"] if (n, o) in acc else Z,
             "packages": acc[(n, o)]["packages"] if (n, o) in acc else Z,
             "products": acc[(n, o)]["products"] if (n, o) in acc else Z,
             "other": acc[(n, o)]["other"] if (n, o) in acc else Z,
             "total": (acc[(n, o)]["treatments"] + acc[(n, o)]["packages"] + acc[(n, o)]["products"] + acc[(n, o)]["other"])
             if (n, o) in acc else Z, "received": money(got.get((n, o), Z))}
            for (n, o) in keys]
    rows.sort(key=lambda r: -r["total"])
    return Table([Col("staff", "Staff"), Col("outlet", "Outlet"), Col("invoices", "Sales", "int", True),
                  Col("treatments", "Treatments", "money"), Col("packages", "Packages", "money"),
                  Col("products", "Products", "money"), Col("other", "Other", "money"), Col("total", "Total (fully paid sales)", "money"),
                  Col("received", "Money received (commission basis)", "money")], rows,
                 notes=["Total = fully paid sales in the period. Money received = payments actually received in the period "
                        "on her sales, including package instalments, less refunds — what commission is worked out on."])


def _item_sales(c, types):
    acc = defaultdict(lambda: {"qty": 0, "units": 0, "gross": Z, "ref": Z, "combos": 0})
    for l in paid_lines(c).filter(item_type__in=types):
        it = l.item
        k = (l.item_type, getattr(it, "sku", ""), it.name, getattr(it, "brand", ""),
             l.invoice.outlet.name if c.by_outlet else "")
        a = acc[k]
        a["qty"] += l.qty
        a["units"] += l.units
        a["gross"] += l.amount
        a["ref"] += l.refunded
        if l.combo_id:
            a["combos"] += l.qty
    return acc


@report("product_sales", "Sales", "Product Sales Report", filters="drosb")
def product_sales(c):
    acc = _item_sales(c, ["PRODUCT"])
    rows = [{"sku": k[1], "product": k[2], "brand": k[3], "outlet": k[4], "units": a["units"], "combos": a["combos"],
             "gross": a["gross"], "refunded": a["ref"], "net": a["gross"] - a["ref"]} for k, a in acc.items()]
    rows.sort(key=lambda r: -r["net"])
    cols = [Col("sku", "SKU"), Col("product", "Product"), Col("brand", "Brand")]
    if c.by_outlet:
        cols.append(Col("outlet", "Outlet"))
    cols += [Col("units", "Units", "int", True), Col("combos", "Of which combos", "int", True), Col("gross", "Gross", "money"),
             Col("refunded", "Refunded", "money"), Col("net", "Net sales", "money")]
    return Table(cols, rows)


@report("treatment_package_sales", "Sales", "Treatment & Package Sales Report", filters="drosb")
def treatment_package_sales(c):
    acc = _item_sales(c, ["SERVICE", "PACKAGE"])
    rows = [{"type": "Package" if k[0] == "PACKAGE" else "Treatment", "code": k[1], "name": k[2], "outlet": k[4],
             "qty": a["qty"], "gross": a["gross"], "refunded": a["ref"], "net": a["gross"] - a["ref"]} for k, a in acc.items()]
    rows.sort(key=lambda r: (r["type"], -r["net"]))
    cols = [Col("type", "Type"), Col("code", "Code"), Col("name", "Treatment / package")]
    if c.by_outlet:
        cols.append(Col("outlet", "Outlet"))
    cols += [Col("qty", "Sold", "int", True), Col("gross", "Gross", "money"), Col("refunded", "Refunded", "money"),
             Col("net", "Net sales", "money")]
    return Table(cols, rows)


@report("outstanding_payment", "Sales", "Outstanding Payment Report", filters="ro",
        desc="Invoices not paid yet, and amounts clients still owe from the previous system.")
def outstanding_payment(c):
    from django.utils import timezone

    from people.models import Client
    today = timezone.localdate()
    rows = []
    qs = Invoice.objects.filter(status__in=[Invoice.Status.UNPAID, Invoice.Status.NEEDS_APPROVAL]).filter(c.oq()) \
        .select_related("outlet", "client__user").order_by("created_at")
    for i in qs:
        due = i.due_date
        rows.append({"ref": i.code, "date": local(i.created_at).date(), "due": due,
                     "overdue": (today - due).days if due and due < today else 0,
                     "client": f"{i.client.user.name} ({i.client.code})" if i.client else "Walk-in", "outlet": i.outlet.name,
                     "status": "Awaiting price approval" if i.status == Invoice.Status.NEEDS_APPROVAL else
                     ("Sent to client" if i.sent_at else "Not sent"), "amount": i.total})
    for cl in Client.objects.filter(outstanding__gt=0).filter(c.oq("home_outlet")).select_related("user", "home_outlet"):
        rows.append({"ref": "Previous system", "date": None, "due": None, "overdue": 0,
                     "client": f"{cl.user.name} ({cl.code})", "outlet": getattr(cl.home_outlet, "name", ""),
                     "status": "Balance carried over", "amount": cl.outstanding})
    return Table([Col("ref", "Invoice"), Col("date", "Issued", "date"), Col("due", "Due", "date"),
                  Col("overdue", "Days overdue", "int", False), Col("client", "Client"), Col("outlet", "Outlet"),
                  Col("status", "Status"), Col("amount", "Amount owed", "money")], rows)


@report("refund_void", "Sales", "Refund / Void / Cancellation Report", filters="dro")
def refund_void(c):
    from core.models import AuditLog
    rows = []
    for r in Refund.objects.filter(at__gte=c.start, at__lt=c.end).filter(c.oq("invoice__outlet")) \
            .select_related("invoice__outlet", "invoice__client__user", "authorised_by"):
        rows.append({"at": local(r.at), "type": "Full refund" if r.is_full else "Partial refund", "ref": r.invoice.code,
                     "outlet": r.invoice.outlet.name,
                     "client": r.invoice.client.user.name if r.invoice.client else "Walk-in",
                     "amount": r.amount, "how": "Client wallet" if r.method == "WALLET" else "Original payment",
                     "reason": r.reason, "by": r.authorised_by.name + (" (PIN)" if r.authorisation == "pin" else "")})
    voids = AuditLog.objects.filter(action="invoice.void", at__gte=c.start, at__lt=c.end).filter(c.oq()).select_related("actor")
    inv = {str(i.pk): i for i in Invoice.objects.filter(pk__in=[v.entity_id for v in voids]).select_related("outlet", "client__user")}
    for v in voids:
        i = inv.get(v.entity_id)
        if not i:
            continue
        rows.append({"at": local(v.at), "type": "Invoice cancelled", "ref": i.code, "outlet": i.outlet.name,
                     "client": i.client.user.name if i.client else "Walk-in", "amount": i.total, "how": "Not paid",
                     "reason": (v.after or {}).get("reason", ""), "by": getattr(v.actor, "name", "")})
    rows.sort(key=lambda r: r["at"])
    return Table([Col("at", "When", "datetime"), Col("type", "What"), Col("ref", "Invoice"), Col("outlet", "Outlet"),
                  Col("client", "Client"), Col("amount", "Amount", "money"), Col("how", "Refunded to"),
                  Col("reason", "Reason"), Col("by", "Authorised by")], rows,
                 notes=["Cancelled appointments are in the Cancelled & No-Show Appointment Report."])
