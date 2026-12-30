"""7. HQ management reports (group-level: need group reports)."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Q, Sum

from bookings.models import Appointment
from core.models import Outlet
from people.models import Client, PackageBalance
from reports.base import AUDIT, HQ, Col, Table, local, money, months, pct, report
from reports.customer_reports import _value_left, trials, _after
from sales.models import Invoice, Payment

Z = Decimal("0")
S = Appointment.Status
DONE = [S.COMPLETED, S.AWAITING_CLIENT, S.FLAGGED]
REGION = dict(Outlet.Region.choices)


def _per_outlet(c):
    acc = defaultdict(lambda: {"net": Z, "gross": Z, "ref": Z, "inv": 0, "collected": Z, "done": 0, "booked": 0,
                               "new": 0, "target": Z, "trials": 0, "converted": 0})
    for r in Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__gte=c.start, paid_at__lt=c.end).filter(c.oq()) \
            .values("outlet_id").annotate(g=Sum("total"), r=Sum("refunded"), n=Count("id")):
        a = acc[r["outlet_id"]]
        a["gross"], a["ref"], a["inv"] = r["g"] or Z, r["r"] or Z, r["n"]
        a["net"] = a["gross"] - a["ref"]
    for r in Payment.objects.filter(at__gte=c.start, at__lt=c.end).exclude(method__in=["PACKAGE", "WALLET"]) \
            .filter(c.oq("invoice__outlet")).values("invoice__outlet_id").annotate(s=Sum("amount")):
        acc[r["invoice__outlet_id"]]["collected"] = r["s"] or Z
    for r in Appointment.objects.filter(start__gte=c.start, start__lt=c.end).filter(c.oq()).values("outlet_id") \
            .annotate(b=Count("id"), d=Count("id", filter=Q(status__in=DONE))):
        acc[r["outlet_id"]]["booked"], acc[r["outlet_id"]]["done"] = r["b"], r["d"]
    for r in Client.objects.filter(Q(legacy_created_at__gte=c.start, legacy_created_at__lt=c.end) |
                                   Q(legacy_created_at__isnull=True, created_at__gte=c.start, created_at__lt=c.end)) \
            .filter(c.oq("home_outlet")).values("home_outlet_id").annotate(n=Count("id")):
        if r["home_outlet_id"]:
            acc[r["home_outlet_id"]]["new"] = r["n"]
    from compensation.models import MonthlyTarget
    want = set(months(c.d_from, c.d_to))
    for t in MonthlyTarget.objects.select_related("staff__user"):
        if (t.year, t.month) in want and t.staff.user.outlet_id and (c.outlet_ids is None or t.staff.user.outlet_id in c.outlet_ids):
            acc[t.staff.user.outlet_id]["target"] += t.amount
    tr = trials(c)
    after = _after(list(tr), {k: v[0] for k, v in tr.items()})
    names = {o.name: o.pk for o in Outlet.objects.all()}
    for cid, (when, svc, oname, sid) in tr.items():
        oid = names.get(oname)
        acc[oid]["trials"] += 1
        if after.get(cid) and after[cid][0]:
            acc[oid]["converted"] += 1
    outlets = {o.pk: o for o in c.outlets()}
    return {oid: a for oid, a in acc.items() if oid in outlets}, outlets


@report("all_outlet_summary", "HQ management", "All Outlet Sales Summary", caps=HQ, filters="dr")
def all_outlet_summary(c):
    acc, outlets = _per_outlet(c)
    rows = []
    for oid, o in outlets.items():
        a = acc.get(oid)
        if not a:
            continue
        rows.append({"region": REGION.get(o.region, "Not set"), "outlet": o.name, "invoices": a["inv"], "gross": a["gross"],
                     "refunded": a["ref"], "net": a["net"], "collected": a["collected"], "booked": a["booked"],
                     "done": a["done"], "new": a["new"]})
    rows.sort(key=lambda r: -r["net"])
    return Table([Col("region", "Region"), Col("outlet", "Outlet"), Col("invoices", "Sales", "int", True), Col("gross", "Gross", "money"),
                  Col("refunded", "Refunded", "money"), Col("net", "Net sales", "money"), Col("collected", "Money collected", "money"),
                  Col("booked", "Appointments", "int", True), Col("done", "Treatments done", "int", True),
                  Col("new", "New clients", "int", True)], rows)


@report("regional_summary", "HQ management", "Regional Sales Summary (JB / KL / Penang / SG)", caps=HQ, filters="d")
def regional_summary(c):
    acc, outlets = _per_outlet(c)
    reg = defaultdict(lambda: defaultdict(lambda: Z))
    for oid, o in outlets.items():
        a = acc.get(oid)
        r = reg[o.region or ""]
        r["outlets"] += 1
        if a:
            for k in ("inv", "gross", "ref", "net", "collected", "done", "new", "target"):
                r[k] += a[k]
    total_net = sum((r["net"] for r in reg.values()), Z)
    order = ["JB", "KL", "PENANG", "SG", "OTHER", ""]
    rows = [{"region": REGION.get(k, "Region not set"), "outlets": int(r["outlets"]), "invoices": int(r["inv"]), "net": r["net"],
             "share": pct(r["net"], total_net), "collected": r["collected"], "target": r["target"],
             "achieved": pct(r["net"], r["target"]) if r["target"] else None, "done": int(r["done"]), "new": int(r["new"])}
            for k, r in sorted(reg.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 9)]
    notes = []
    if "" in reg:
        notes.append("Some outlets have no region yet — set it on the Outlets page.")
    return Table([Col("region", "Region"), Col("outlets", "Outlets", "int", True), Col("invoices", "Sales", "int", True),
                  Col("net", "Net sales", "money"), Col("share", "Share %", "pct"), Col("collected", "Money collected", "money"),
                  Col("target", "Staff targets", "money"), Col("achieved", "Achieved %", "pct"),
                  Col("done", "Treatments done", "int", True), Col("new", "New clients", "int", True)], rows, notes=notes)


@report("outlet_performance", "HQ management", "Outlet Performance Report", caps=HQ, filters="dr")
def outlet_performance(c):
    from people.models import StaffProfile
    acc, outlets = _per_outlet(c)
    heads = dict(StaffProfile.objects.filter(user__is_active=True, is_beautician=True).values("user__outlet_id")
                 .annotate(n=Count("id")).values_list("user__outlet_id", "n"))
    rows = []
    for oid, o in outlets.items():
        a = acc.get(oid)
        if not a:
            continue
        n = heads.get(oid, 0)
        rows.append({"outlet": o.name, "region": REGION.get(o.region, ""), "net": a["net"], "target": a["target"],
                     "achieved": pct(a["net"], a["target"]) if a["target"] else None,
                     "avg": money(a["net"] / a["inv"]) if a["inv"] else Z, "done": a["done"],
                     "show": pct(a["done"], a["booked"]), "new": a["new"], "trials": a["trials"],
                     "conv": pct(a["converted"], a["trials"]), "beauticians": n,
                     "per_head": money(a["net"] / n) if n else None})
    rows.sort(key=lambda r: -r["net"])
    return Table([Col("outlet", "Outlet"), Col("region", "Region"), Col("net", "Net sales", "money"), Col("target", "Target", "money"),
                  Col("achieved", "Achieved %", "pct"), Col("avg", "Average sale", "money", False),
                  Col("done", "Treatments done", "int", True), Col("show", "Done % of booked", "pct"),
                  Col("new", "New clients", "int", True), Col("trials", "Trials", "int", True), Col("conv", "Trial → package %", "pct"),
                  Col("beauticians", "Beauticians", "int", True), Col("per_head", "Sales per beautician", "money", False)], rows)


@report("target_achievement", "HQ management", "Sales Target Achievement Report", caps=HQ, filters="drob",
        desc="Outlet targets (the sum of their staff's monthly targets) against net sales; tick 'by outlet' off for the group.")
def target_achievement(c):
    acc, outlets = _per_outlet(c)
    rows = []
    if c.by_outlet or c.outlet_ids is not None:
        for oid, o in outlets.items():
            a = acc.get(oid)
            if not a:
                continue
            rows.append({"name": o.name, "target": a["target"], "net": a["net"],
                         "achieved": pct(a["net"], a["target"]) if a["target"] else None,
                         "gap": (a["target"] - a["net"]) if a["target"] > a["net"] else Z,
                         "met": ("Yes" if a["net"] >= a["target"] else "No") if a["target"] else "No target"})
    tgt = sum((a["target"] for a in acc.values()), Z)
    net = sum((a["net"] for a in acc.values()), Z)
    if not rows:
        rows.append({"name": "Whole group", "target": tgt, "net": net, "achieved": pct(net, tgt) if tgt else None,
                     "gap": (tgt - net) if tgt > net else Z, "met": ("Yes" if net >= tgt else "No") if tgt else "No target"})
    return Table([Col("name", "Outlet"), Col("target", "Target", "money"), Col("net", "Net sales", "money"),
                  Col("achieved", "Achieved %", "pct"), Col("gap", "Short by", "money"), Col("met", "Met")], rows,
                 notes=["Targets are set per person on Commission Rules → Targets."])


@report("outstanding_package_value", "HQ management", "Outstanding Package Value Report", caps=HQ, filters="rob",
        desc="Treatments clients have paid for but not used yet (a liability), as of now.")
def outstanding_package_value(c):
    acc = defaultdict(lambda: {"clients": set(), "packages": 0, "sessions": 0, "value": Z, "owing": Z, "expired": 0})
    from django.utils import timezone
    today = timezone.localdate()
    for b in PackageBalance.objects.filter(sessions_left__gt=0).filter(c.oq("client__home_outlet")) \
            .select_related("package", "client__home_outlet", "service"):
        k = getattr(b.client.home_outlet, "name", "No home outlet") if c.by_outlet else (b.package.name if b.package else b.service.name)
        a = acc[k]
        a["clients"].add(b.client_id)
        a["packages"] += 1
        a["sessions"] += b.sessions_left
        a["value"] += _value_left(b)
        a["owing"] += b.client_owing
        if b.expires and b.expires < today:
            a["expired"] += b.sessions_left
    rows = [{"name": k, "clients": len(a["clients"]), "packages": a["packages"], "sessions": a["sessions"], "value": a["value"],
             "owing": a["owing"], "expired": a["expired"]} for k, a in sorted(acc.items(), key=lambda kv: -kv[1]["value"])]
    return Table([Col("name", "Outlet" if c.by_outlet else "Package / treatment"), Col("clients", "Clients", "int", True),
                  Col("packages", "Packages", "int", True), Col("sessions", "Sessions owed", "int", True),
                  Col("value", "Value owed", "money"), Col("owing", "Clients still owe", "money"),
                  Col("expired", "Sessions past expiry", "int", True)], rows,
                 notes=["Value uses the value carried over from the previous system, or the package price for the sessions left."])


@report("audit_trail", "HQ management", "System Audit Trail Report", caps=AUDIT, all_caps=("audit.all",), filters="droc",
        desc="Everything that was changed, approved, refunded, exported or opened, and by whom.")
def audit_trail(c):
    from core.models import AuditLog
    qs = AuditLog.objects.filter(at__gte=c.start, at__lt=c.end).select_related("actor", "outlet").order_by("at")
    if c.outlet_ids is not None:
        qs = qs.filter(outlet_id__in=c.outlet_ids)
    if c.staff:
        from people.models import StaffProfile
        uid = StaffProfile.objects.filter(pk=c.staff).values_list("user_id", flat=True).first()
        qs = qs.filter(actor_id=uid)
    if c.q:
        qs = qs.filter(Q(action__icontains=c.q) | Q(entity__icontains=c.q) | Q(actor__name__icontains=c.q) | Q(entity_id=c.q))
    rows = []
    for a in qs[:50000]:
        after = a.after if isinstance(a.after, dict) else {}
        summary = ", ".join(f"{k}: {v}" for k, v in list(after.items())[:6] if not isinstance(v, (list, dict)))[:300]
        rows.append({"at": local(a.at), "who": getattr(a.actor, "name", "System"), "role": a.actor_role,
                     "outlet": getattr(a.outlet, "name", ""), "action": a.action, "record": f"{a.entity} {a.entity_id}".strip(),
                     "details": summary, "pin": "Yes" if a.pin_used else "", "ip": a.ip or ""})
    return Table([Col("at", "When", "datetime"), Col("who", "Who"), Col("role", "Role"), Col("outlet", "Outlet"),
                  Col("action", "Action"), Col("record", "Record"), Col("details", "Details"), Col("pin", "PIN used"),
                  Col("ip", "IP")], rows, total_row=False)
