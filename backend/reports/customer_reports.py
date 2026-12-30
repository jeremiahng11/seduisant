"""3. Customer reports."""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Max, Q, Sum
from django.utils import timezone

from bookings.models import Appointment, AppointmentItem
from people.models import Client, PackageBalance
from reports.base import Col, Table, local, money, pct, report
from sales.models import Invoice, InvoiceLine

Z = Decimal("0")
DONE = [Appointment.Status.COMPLETED, Appointment.Status.AWAITING_CLIENT, Appointment.Status.CHECKED_IN,
        Appointment.Status.FLAGGED]


def _clients(c):
    qs = Client.objects.filter(c.oq("home_outlet")).select_related("user", "home_outlet", "consultant__user")
    if c.staff:
        qs = qs.filter(Q(consultant_id=c.staff) | Q(tagged_staff=c.staff)).distinct()
    if c.q:
        qs = qs.filter(Q(code__icontains=c.q) | Q(user__name__icontains=c.q) | Q(user__phone__icontains=c.q))
    return qs


def _with_activity(qs):
    return qs.annotate(last_appt=Max("appointments__start", filter=Q(appointments__status__in=DONE)),
                       last_paid=Max("invoices__paid_at"),
                       spent=Sum("invoices__total", filter=Q(invoices__status=Invoice.Status.PAID)))


def _last(cl):
    vals = [v for v in (cl.last_appt, cl.last_paid, cl.legacy_last_visit) if v]
    return local(max(vals)) if vals else None


def _phone(u):
    return "" if (u.phone or "").startswith("~") else u.phone


def _crow(cl):
    last = _last(cl)
    return {"code": cl.code, "client": cl.user.name, "phone": _phone(cl.user) or cl.contact_phone,
            "outlet": getattr(cl.home_outlet, "name", ""), "consultant": cl.consultant.user.name if cl.consultant else cl.legacy_consultant,
            "joined": local(cl.legacy_created_at or cl.created_at).date() if (cl.legacy_created_at or cl.created_at) else None,
            "last_visit": last.date() if last else None, "spent": (cl.spent or Z) + cl.legacy_total_paid,
            "wallet": cl.wallet_balance, "source": cl.source, "consent": "Yes" if cl.marketing_consent else "No"}


CCOLS = [Col("code", "Client code"), Col("client", "Name"), Col("phone", "Mobile"), Col("outlet", "Home outlet"),
         Col("consultant", "Consultant"), Col("joined", "Joined", "date"), Col("last_visit", "Last visit", "date"),
         Col("spent", "Total spent", "money"), Col("wallet", "Wallet", "money"), Col("source", "Source"),
         Col("consent", "Marketing OK")]


@report("customer_listing", "Customers", "Customer Listing", filters="rosc")
def customer_listing(c):
    return Table(CCOLS, [_crow(cl) for cl in _with_activity(_clients(c)).order_by("user__name")],
                 notes=["Total spent includes what was paid in the previous system."])


@report("new_customers", "Customers", "New Customer Report", filters="drosb")
def new_customers(c):
    qs = _clients(c).filter(Q(legacy_created_at__gte=c.start, legacy_created_at__lt=c.end) |
                            Q(legacy_created_at__isnull=True, created_at__gte=c.start, created_at__lt=c.end))
    rows = [_crow(cl) for cl in _with_activity(qs).order_by("created_at")]
    return Table(CCOLS, rows)


def trials(c, d_from=None):
    """{client_id: (date, treatment name, outlet name)} — each client's first trial treatment in the period."""
    first = {}
    items = AppointmentItem.objects.filter(service__one_per_client=True, appointment__status__in=DONE,
                                           appointment__start__gte=c.start, appointment__start__lt=c.end) \
        .filter(c.oq("appointment__outlet")).select_related("appointment__outlet", "service")
    for it in items:
        a = it.appointment
        if a.client_id not in first or a.start < first[a.client_id][0]:
            first[a.client_id] = (a.start, it.service.name, a.outlet.name, a.doer_id if hasattr(a, "doer_id") else a.therapist_id)
    lines = InvoiceLine.objects.filter(service__one_per_client=True, invoice__status=Invoice.Status.PAID,
                                       invoice__paid_at__gte=c.start, invoice__paid_at__lt=c.end,
                                       invoice__client__isnull=False).filter(c.oq("invoice__outlet")) \
        .select_related("invoice__outlet", "service").prefetch_related("credits")
    for l in lines:
        i = l.invoice
        if i.client_id not in first or i.paid_at < first[i.client_id][0]:
            cr = next(iter(l.credits.all()), None)
            first[i.client_id] = (i.paid_at, l.service.name, i.outlet.name, cr.staff_id if cr else None)
    return first


def _after(client_ids, since):
    """Paid sales after each client's trial: {client: (package bought?, amount)}"""
    out = defaultdict(lambda: [False, Z])
    for l in InvoiceLine.objects.filter(invoice__client_id__in=client_ids, invoice__status=Invoice.Status.PAID) \
            .select_related("invoice", "service"):
        t = since.get(l.invoice.client_id)
        if not t or l.invoice.paid_at <= t:
            continue
        if l.item_type == "SERVICE" and l.service and l.service.one_per_client:
            continue
        o = out[l.invoice.client_id]
        o[0] = o[0] or l.item_type == "PACKAGE"
        o[1] += l.amount - l.refunded
    return out


@report("first_trial", "Customers", "First Trial Customer Report", filters="dros",
        desc="Clients who had a first-trial treatment (treatments marked 'one per client') in the period, and what they bought after.")
def first_trial(c):
    from people.models import StaffProfile
    t = trials(c)
    if c.staff:
        t = {k: v for k, v in t.items() if v[3] == c.staff}
    clients = {cl.pk: cl for cl in Client.objects.filter(pk__in=t).select_related("user", "consultant__user")}
    staff = {s.pk: s.user.name for s in StaffProfile.objects.filter(pk__in={v[3] for v in t.values() if v[3]}).select_related("user")}
    after = _after(list(t), {k: v[0] for k, v in t.items()})
    rows = []
    for cid, (when, name, outlet, sid) in sorted(t.items(), key=lambda kv: kv[1][0]):
        cl = clients[cid]
        a = after.get(cid, [False, Z])
        rows.append({"date": local(when).date(), "code": cl.code, "client": cl.user.name, "phone": _phone(cl.user),
                     "trial": name, "outlet": outlet, "by": staff.get(sid, ""),
                     "converted": "Yes — package" if a[0] else ("Bought other items" if a[1] else "Not yet"), "after": a[1]})
    return Table([Col("date", "Trial date", "date"), Col("code", "Client code"), Col("client", "Client"), Col("phone", "Mobile"),
                  Col("trial", "Trial treatment"), Col("outlet", "Outlet"), Col("by", "Beautician"),
                  Col("converted", "Converted?"), Col("after", "Spent after trial", "money")], rows)


@report("customer_conversion", "Customers", "Customer Conversion Report", filters="drosb",
        desc="Trial clients in the period who went on to buy a package (by outlet and beautician).")
def customer_conversion(c):
    from people.models import StaffProfile
    t = trials(c)
    after = _after(list(t), {k: v[0] for k, v in t.items()})
    staff = {s.pk: s.user.name for s in StaffProfile.objects.filter(pk__in={v[3] for v in t.values() if v[3]}).select_related("user")}
    acc = defaultdict(lambda: {"trials": 0, "pkg": 0, "any": 0, "rev": Z})
    for cid, (when, name, outlet, sid) in t.items():
        if c.staff and sid != c.staff:
            continue
        k = (outlet if c.by_outlet or True else "", staff.get(sid, "Not recorded"))
        a = acc[k]
        a["trials"] += 1
        got = after.get(cid)
        if got:
            a["pkg"] += 1 if got[0] else 0
            a["any"] += 1 if got[1] else 0
            a["rev"] += got[1]
    rows = [{"outlet": o, "staff": s, "trials": a["trials"], "packages": a["pkg"], "rate": pct(a["pkg"], a["trials"]),
             "any": a["any"], "any_rate": pct(a["any"], a["trials"]), "revenue": a["rev"]}
            for (o, s), a in sorted(acc.items())]
    return Table([Col("outlet", "Outlet"), Col("staff", "Beautician"), Col("trials", "Trial clients", "int", True),
                  Col("packages", "Bought a package", "int", True), Col("rate", "Package conversion %", "pct"),
                  Col("any", "Bought anything", "int", True), Col("any_rate", "Any purchase %", "pct"),
                  Col("revenue", "Sales after trial", "money")], rows)


@report("purchase_history", "Customers", "Customer Purchase History", filters="drosc",
        desc="Every item each client bought and paid for. Search a client by name, code or mobile.")
def purchase_history(c):
    qs = InvoiceLine.objects.filter(invoice__status=Invoice.Status.PAID, invoice__paid_at__gte=c.start,
                                    invoice__paid_at__lt=c.end, invoice__client__isnull=False).filter(c.oq("invoice__outlet")) \
        .select_related("invoice__outlet", "invoice__client__user", "service", "package", "product", "combo") \
        .prefetch_related("credits__staff__user").order_by("invoice__client__user__name", "invoice__paid_at")
    if c.q:
        qs = qs.filter(Q(invoice__client__code__icontains=c.q) | Q(invoice__client__user__name__icontains=c.q) |
                       Q(invoice__client__user__phone__icontains=c.q))
    if c.staff:
        qs = qs.filter(credits__staff_id=c.staff).distinct()
    rows = []
    for l in qs[:20000]:
        i = l.invoice
        rows.append({"date": local(i.paid_at).date(), "code": i.client.code, "client": i.client.user.name, "invoice": i.code,
                     "outlet": i.outlet.name, "type": {"SERVICE": "Treatment", "PACKAGE": "Package", "PRODUCT": "Product"}.get(l.item_type, "Other"),
                     "item": l.item.name + (f" ({l.description})" if l.combo_id else ""), "qty": l.qty, "amount": l.amount,
                     "refunded": l.refunded, "staff": ", ".join(cr.staff.user.name for cr in l.credits.all())})
    return Table([Col("date", "Date", "date"), Col("code", "Client code"), Col("client", "Client"), Col("invoice", "Invoice"),
                  Col("outlet", "Outlet"), Col("type", "Type"), Col("item", "Item"), Col("qty", "Qty", "int", True),
                  Col("amount", "Amount", "money"), Col("refunded", "Refunded", "money"), Col("staff", "Sold by")], rows)


@report("treatment_history", "Customers", "Customer Treatment History", filters="drosc")
def treatment_history(c):
    qs = Appointment.objects.filter(start__gte=c.start, start__lt=c.end).filter(c.oq()) \
        .exclude(status__in=[Appointment.Status.CANCELLED, Appointment.Status.RELEASED]) \
        .select_related("client__user", "outlet", "therapist__user", "performer__user") \
        .prefetch_related("items__service", "items__package_balance__package").order_by("client__user__name", "start")
    if c.q:
        qs = qs.filter(Q(client__code__icontains=c.q) | Q(client__user__name__icontains=c.q) | Q(client__user__phone__icontains=c.q))
    if c.staff:
        qs = qs.filter(Q(therapist_id=c.staff) | Q(performer_id=c.staff))
    rows = []
    for a in qs[:20000]:
        items = list(a.items.all())
        rows.append({"date": local(a.start), "code": a.client.code, "client": a.client.user.name, "outlet": a.outlet.name,
                     "treatments": ", ".join(it.service.name for it in items),
                     "from_package": ", ".join(sorted({it.package_balance.package.name if it.package_balance and it.package_balance.package
                                                      else ("Package" if it.package_balance else "Paid") for it in items})),
                     "beautician": a.doer.user.name, "status": a.get_status_display()})
    return Table([Col("date", "Date", "datetime"), Col("code", "Client code"), Col("client", "Client"), Col("outlet", "Outlet"),
                  Col("treatments", "Treatments"), Col("from_package", "Paid with"), Col("beautician", "Beautician"),
                  Col("status", "Status")], rows)


def _value_left(b):
    if b.value:
        return b.value
    if b.package_id and b.package.sessions:
        return money(b.package.normal_price * b.sessions_left / b.package.sessions)
    return Z


@report("package_balance", "Customers", "Customer Package Balance Report", filters="rosc",
        desc="Sessions clients still have, as of now.")
def package_balance(c):
    qs = PackageBalance.objects.filter(sessions_left__gt=0).filter(c.oq("client__home_outlet")) \
        .select_related("client__user", "client__home_outlet", "service", "package").order_by("client__user__name")
    if c.q:
        qs = qs.filter(Q(client__code__icontains=c.q) | Q(client__user__name__icontains=c.q))
    if c.staff:
        qs = qs.filter(Q(client__consultant_id=c.staff) | Q(client__tagged_staff=c.staff)).distinct()
    today = timezone.localdate()
    rows = [{"code": b.client.code, "client": b.client.user.name, "outlet": getattr(b.client.home_outlet, "name", ""),
             "package": b.package.name if b.package else (b.note or "—"), "treatment": b.service.name,
             "total": b.sessions_total, "left": b.sessions_left, "locked": b.sessions_locked, "expires": b.expires,
             "expired": "Expired" if b.expires and b.expires < today else "", "value": _value_left(b), "owing": b.client_owing,
             "source": b.source}
            for b in qs]
    return Table([Col("code", "Client code"), Col("client", "Client"), Col("outlet", "Home outlet"), Col("package", "Package"),
                  Col("treatment", "Treatment"), Col("total", "Sessions bought", "int", True), Col("left", "Sessions left", "int", True),
                  Col("locked", "Locked (unpaid)", "int", True), Col("expires", "Expires", "date"), Col("expired", ""),
                  Col("value", "Value left", "money"), Col("owing", "Client owes", "money"), Col("source", "Source")], rows)


@report("inactive_customers", "Customers", "Inactive Customer Report", filters="rosn",
        desc="Clients with no visit or purchase for the chosen number of days.")
def inactive_customers(c):
    cutoff = timezone.now() - timedelta(days=c.days)
    rows = []
    for cl in _with_activity(_clients(c)).order_by("user__name"):
        last = _last(cl)
        if last is None or last < cutoff:
            r = _crow(cl)
            r["days"] = (timezone.localdate() - last.date()).days if last else None
            rows.append(r)
    rows.sort(key=lambda r: -(r["days"] or 99999))
    return Table(CCOLS[:7] + [Col("days", "Days since last visit", "int", False), Col("spent", "Total spent", "money"),
                              Col("wallet", "Wallet", "money"), Col("consent", "Marketing OK")], rows,
                 notes=[f"No visit or purchase for {c.days} days or more (including the previous system's last visit)."])
