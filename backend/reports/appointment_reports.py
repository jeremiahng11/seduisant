"""4. Appointment & treatment reports."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Q

from bookings.models import Appointment, AppointmentItem
from people.models import SessionLedger
from reports.base import Col, Table, local, money, pct, report

S = Appointment.Status
Z = Decimal("0")


def _appts(c):
    qs = Appointment.objects.filter(start__gte=c.start, start__lt=c.end).filter(c.oq()).select_related("outlet")
    if c.staff:
        qs = qs.filter(Q(therapist_id=c.staff) | Q(performer_id=c.staff))
    return qs


def _period(c, fmt, label):
    acc = defaultdict(lambda: defaultdict(int))
    for a in _appts(c):
        k = (local(a.start).strftime(fmt), a.outlet.name if c.by_outlet else "")
        x = acc[k]
        x["booked"] += 1
        x["app" if a.source == "APP" else "staff"] += 1
        if a.status in (S.COMPLETED, S.AWAITING_CLIENT, S.FLAGGED):
            x["done"] += 1
        elif a.status == S.CANCELLED:
            x["cancelled"] += 1
        elif a.status == S.NO_SHOW:
            x["noshow"] += 1
        elif a.status == S.RELEASED:
            x["released"] += 1
        else:
            x["open"] += 1
    rows = [{"period": p, "outlet": o, **x, "rate": pct(x["done"], x["booked"])} for (p, o), x in sorted(acc.items())]
    cols = [Col("period", label, "date" if fmt == "%Y-%m-%d" else "text")] + ([Col("outlet", "Outlet")] if c.by_outlet else []) + [
        Col("booked", "Booked", "int", True), Col("done", "Done", "int", True), Col("open", "Upcoming / in progress", "int", True),
        Col("cancelled", "Cancelled", "int", True), Col("noshow", "No-show", "int", True),
        Col("released", "Released (unpaid)", "int", True), Col("rate", "Done %", "pct"),
        Col("app", "Booked in app", "int", True), Col("staff", "Booked by staff", "int", True)]
    return Table(cols, rows)


@report("daily_appointments", "Appointments & treatments", "Daily Appointment Report", filters="drosb",
        all_caps=("reports.group", "bookings.all"))
def daily_appointments(c):
    return _period(c, "%Y-%m-%d", "Date")


@report("monthly_appointments", "Appointments & treatments", "Monthly Appointment Report", filters="drosb",
        all_caps=("reports.group", "bookings.all"))
def monthly_appointments(c):
    return _period(c, "%Y-%m", "Month")


@report("treatment_redemption", "Appointments & treatments", "Treatment Redemption Report", filters="drosc",
        desc="Package sessions used in the period.", all_caps=("reports.group", "bookings.all"))
def treatment_redemption(c):
    qs = SessionLedger.objects.filter(delta__lt=0, at__gte=c.start, at__lt=c.end) \
        .exclude(kind=SessionLedger.Kind.ADJUST) \
        .select_related("balance__client__user", "balance__service", "balance__package", "appointment__outlet",
                        "appointment__therapist__user", "appointment__performer__user", "by").order_by("at")
    if c.outlet_ids is not None:
        qs = qs.filter(Q(appointment__outlet_id__in=c.outlet_ids) |
                       Q(appointment__isnull=True, balance__client__home_outlet_id__in=c.outlet_ids))
    if c.staff:
        qs = qs.filter(Q(appointment__therapist_id=c.staff) | Q(appointment__performer_id=c.staff))
    if c.q:
        qs = qs.filter(Q(balance__client__code__icontains=c.q) | Q(balance__client__user__name__icontains=c.q))
    # reversals cancel out a held deduction: show the net per appointment
    rows = []
    for e in qs:
        b, a = e.balance, e.appointment
        unit = (b.package.normal_price / b.package.sessions) if b.package_id and b.package.sessions else Z
        rows.append({"date": local(e.at), "code": b.client.code, "client": b.client.user.name,
                     "treatment": b.service.name, "package": b.package.name if b.package else (b.note or ""),
                     "sessions": -e.delta, "value": money(unit * -e.delta), "outlet": a.outlet.name if a else "",
                     "beautician": (a.doer.user.name if a.doer else "Pending") if a else getattr(e.by, "name", ""),
                     "status": "Confirmed by client" if e.kind == "FINAL" else "Awaiting client confirmation",
                     "appointment": a.code if a else ""})
    reversed_n = SessionLedger.objects.filter(kind=SessionLedger.Kind.REVERSED, at__gte=c.start, at__lt=c.end).count()
    return Table([Col("date", "When", "datetime"), Col("code", "Client code"), Col("client", "Client"), Col("treatment", "Treatment"),
                  Col("package", "From package"), Col("sessions", "Sessions used", "int", True), Col("value", "Value (approx.)", "money"),
                  Col("outlet", "Outlet"), Col("beautician", "Beautician"), Col("status", "Status"), Col("appointment", "Appointment")],
                 rows, notes=[f"{reversed_n} sessions were given back to clients in the period (disputes / mistakes)."] if reversed_n else [])


@report("staff_treatment_performance", "Appointments & treatments", "Staff Treatment Performance Report", filters="dros",
        all_caps=("reports.group", "bookings.all"))
def staff_treatment_performance(c):
    from bookings.models import TreatmentConfirmation
    acc = defaultdict(lambda: {"appts": 0, "items": 0, "clients": set(), "sp": Z, "value": Z, "noshow": 0, "cancel": 0,
                               "disputed": 0, "minutes": 0})
    qs = _appts(c).select_related("therapist__user__outlet", "performer__user__outlet").prefetch_related("items")
    for a in qs:
        d = a.doer
        x = acc[(d.user.name, getattr(d.user.outlet, "name", "")) if d else ("Pending", a.outlet.name)]
        if a.status in (S.COMPLETED, S.AWAITING_CLIENT, S.FLAGGED):
            x["appts"] += 1
            x["clients"].add(a.client_id)
            x["minutes"] += int((a.end - a.start).total_seconds() // 60)
            for it in a.items.all():
                x["items"] += 1
                x["sp"] += it.service_points
                x["value"] += it.price
        elif a.status == S.NO_SHOW:
            x["noshow"] += 1
        elif a.status == S.CANCELLED:
            x["cancel"] += 1
    for t in TreatmentConfirmation.objects.filter(appointment__in=_appts(c), status__in=["DISPUTED", "RESOLVED_REVERSED"]) \
            .select_related("beautician__user__outlet"):
        acc[(t.beautician.user.name, getattr(t.beautician.user.outlet, "name", ""))]["disputed"] += 1
    rows = [{"staff": n, "outlet": o, "appts": x["appts"], "items": x["items"], "clients": len(x["clients"]),
             "hours": round(x["minutes"] / 60, 1), "sp": x["sp"], "value": x["value"], "noshow": x["noshow"],
             "cancel": x["cancel"], "disputed": x["disputed"]} for (n, o), x in acc.items()]
    rows.sort(key=lambda r: -r["items"])
    return Table([Col("staff", "Beautician"), Col("outlet", "Outlet"), Col("appts", "Appointments done", "int", True),
                  Col("items", "Treatments done", "int", True), Col("clients", "Clients served", "int", True),
                  Col("hours", "Treatment hours", "num", True), Col("sp", "Service points", "num", True),
                  Col("value", "Paid treatment value", "money"), Col("noshow", "No-shows", "int", True),
                  Col("cancel", "Cancelled", "int", True), Col("disputed", "Disputed by client", "int", True)], rows)


@report("cancelled_no_show", "Appointments & treatments", "Cancelled & No-Show Appointment Report", filters="drosc",
        all_caps=("reports.group", "bookings.all"))
def cancelled_no_show(c):
    qs = _appts(c).filter(status__in=[S.CANCELLED, S.NO_SHOW, S.RELEASED]) \
        .select_related("client__user", "therapist__user").prefetch_related("items__service").order_by("start")
    if c.q:
        qs = qs.filter(Q(client__code__icontains=c.q) | Q(client__user__name__icontains=c.q))
    rows = [{"date": local(a.start), "code": a.code, "client": a.client.user.name, "client_code": a.client.code,
             "outlet": a.outlet.name, "beautician": a.therapist.user.name if a.therapist else "Pending",
             "treatments": ", ".join(i.service.name for i in a.items.all()), "status": a.get_status_display(),
             "reason": a.cancel_reason, "cancelled": local(a.cancelled_at), "source": a.get_source_display()} for a in qs]
    return Table([Col("date", "Appointment", "datetime"), Col("code", "Ref"), Col("client", "Client"), Col("client_code", "Client code"),
                  Col("outlet", "Outlet"), Col("beautician", "Beautician"), Col("treatments", "Treatments"), Col("status", "Status"),
                  Col("reason", "Reason"), Col("cancelled", "Cancelled on", "datetime"), Col("source", "Booked by")], rows)
