"""5. Staff & payroll reports. Commission, bonus and payroll figures need the payroll feature (Owner / Payroll group)."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from reports.base import HR, PAY, Col, Table, local, money, months, pct, report

Z = Decimal("0")
HR_ALL = ("attendance.all", "hr.approve_all", "reports.group")


def _staff_q(c, field="staff"):
    q = Q()
    if c.staff:
        q &= Q(**{f"{field}_id": c.staff})
    if c.outlet_ids is not None:
        q &= Q(**{f"{field}__user__outlet_id__in": c.outlet_ids})
    return q


@report("attendance", "Staff & payroll", "Staff Attendance Report", caps=HR, all_caps=HR_ALL, filters="dros",
        desc="One line per person per day: rostered shift, first clock-in, last clock-out, hours, lateness and leave.")
def attendance(c):
    from people.models import Shift
    from workforce.models import ClockEvent, LeaveRequest
    days = defaultdict(lambda: {"events": [], "shift": None, "outlet": ""})
    ev = ClockEvent.objects.filter(at__gte=c.start, at__lt=c.end, result__in=["ACCEPTED", "CORRECTED"]) \
        .filter(c.oq()).select_related("staff__user", "outlet").order_by("at")
    if c.staff:
        ev = ev.filter(staff_id=c.staff)
    for e in ev:
        d = days[(e.staff_id, local(e.at).date())]
        d["events"].append(e)
        d["name"], d["outlet"] = e.staff.user.name, e.outlet.name
    sh = Shift.objects.filter(date__gte=c.d_from, date__lte=c.d_to).filter(c.oq()).select_related("staff__user", "outlet")
    if c.staff:
        sh = sh.filter(staff_id=c.staff)
    for s in sh:
        d = days[(s.staff_id, s.date)]
        d["shift"] = s
        d.setdefault("name", s.staff.user.name)
        d["outlet"] = d["outlet"] or s.outlet.name
    leave = defaultdict(str)
    for lr in LeaveRequest.objects.filter(status="APPROVED", starts__lte=c.d_to, ends__gte=c.d_from) \
            .filter(_staff_q(c)).select_related("leave_type"):
        day = max(lr.starts, c.d_from)
        while day <= min(lr.ends, c.d_to):
            leave[(lr.staff_id, day)] = lr.leave_type.name + (" (half day)" if lr.half_day else "")
            if (lr.staff_id, day) not in days and day.weekday() < 6:
                days[(lr.staff_id, day)]["name"] = lr.staff.user.name
            day += timedelta(days=1)
    from workforce import attendance_day as A
    dd = A.days(list({k[0] for k in days}), c.d_from, c.d_to) if days else {}
    rows = []
    tz = timezone.get_current_timezone()
    for (sid, day), d in sorted(days.items(), key=lambda kv: (kv[1].get("name", ""), kv[0][1])):
        evs = d["events"]
        ins = [e.at for e in evs if e.kind == "IN"]
        outs = [e.at for e in evs if e.kind == "OUT"]
        first, last = (min(ins) if ins else None), (max(outs) if outs else None)
        brk, start = 0, None
        for e in evs:
            if e.kind == "BREAK_START":
                start = e.at
            elif e.kind == "BREAK_END" and start:
                brk += (e.at - start).total_seconds()
                start = None
        worked = round(((last - first).total_seconds() - brk) / 3600, 2) if first and last and last > first else None
        s = d["shift"]
        a = dd.get((sid, day)) or {}
        late, early = a.get("late_min") or 0, a.get("early_min") or 0
        excused = ", ".join(x for x, ok in (("late", a.get("late_excused")), ("early", a.get("early_excused"))) if ok)
        rm_ = a.get("remark")
        status = leave.get((sid, day)) or (
            ("Worked on day off" if first else "Off") if s and s.kind == "OFF" else
            "Present" if first else ("Absent" if s and s.kind in ("WORK", "STAND_IN") and day < timezone.localdate() else
                                     "Not clocked in"))
        rows.append({"date": day, "staff": d.get("name", ""), "outlet": d["outlet"],
                     "shift": f"{s.start:%H:%M}–{s.end:%H:%M}" if s and s.start and s.end else (s.get_kind_display() if s else ""),
                     "in": local(first).strftime("%H:%M") if first else "", "out": local(last).strftime("%H:%M") if last else "",
                     "breaks": round(brk / 60) if brk else 0, "hours": a.get("worked_h") or worked, "late": late or 0, "early": early,
                     "late_hm": A.fmt_mins(late) if late else "", "early_hm": A.fmt_mins(early) if early else "",
                     "clocks": " · ".join(f"{local(e.at):%H:%M} {e.kind.lower().replace('_', ' ')}" for e in evs),
                     "excused": excused, "remark": rm_.remark if rm_ else "", "status": status})
    return Table([Col("date", "Date", "date"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("shift", "Rostered"),
                  Col("in", "First in"), Col("out", "Last out"), Col("breaks", "Break mins", "int", True),
                  Col("hours", "Hours worked", "num", True), Col("clocks", "All clocks"), Col("late_hm", "Late"), Col("late", "Late (mins)", "int", True),
                  Col("early_hm", "Left early"), Col("early", "Left early (mins)", "int", True), Col("excused", "Excused"), Col("remark", "Manager's remark"),
                  Col("status", "Status")], rows)


@report("clock_events", "Staff & payroll", "Clock-In & Clock-Out Report", caps=HR, all_caps=HR_ALL, filters="dros",
        desc="Every clock-in, clock-out and break, including attempts that were blocked.")
def clock_events(c):
    from workforce.models import ClockEvent
    qs = ClockEvent.objects.filter(at__gte=c.start, at__lt=c.end).filter(c.oq()).select_related("staff__user", "outlet").order_by("at")
    if c.staff:
        qs = qs.filter(staff_id=c.staff)
    rows = []
    for e in qs:
        failed = [k for k, v in (e.checks or {}).items() if v is False]
        rows.append({"at": local(e.at), "staff": e.staff.user.name, "outlet": e.outlet.name,
                     "kind": {"IN": "Clock in", "OUT": "Clock out", "BREAK_START": "Break start", "BREAK_END": "Break end"}.get(e.kind, e.kind),
                     "result": e.get_result_display(), "distance": e.distance_m, "ip": e.ip or "",
                     "selfie": "Yes" if e.selfie else "", "failed": ", ".join(failed)})
    return Table([Col("at", "When", "datetime"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("kind", "What"),
                  Col("result", "Result"), Col("distance", "Distance (m)", "int", False), Col("ip", "IP"),
                  Col("selfie", "Selfie"), Col("failed", "Checks failed")], rows)


def _credited_by_month(c):
    """{(staff_id, y, m): money received (less refunds) credited to her} for the whole months in range —
    the same basis as commission: unpaid balances don't count until they're paid."""
    from compensation.services import credited_amounts
    start = timezone.make_aware(datetime.combine(c.d_from.replace(day=1), datetime.min.time()))
    nxt = (c.d_to.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = timezone.make_aware(datetime.combine(nxt, datetime.min.time()))
    out = defaultdict(lambda: Z)
    for sid, line, amount, when in credited_amounts(start, end, [c.staff] if c.staff else None):
        w = local(when)
        out[(sid, w.year, w.month)] += money(amount)
    return out


@report("staff_targets", "Staff & payroll", "Staff Personal Sales Target Report", filters="dros",
        desc="Monthly target against the money received on each person's sales (whole months; unpaid balances excluded, as for commission).")
def staff_targets(c):
    from compensation.models import MonthlyTarget
    from people.models import StaffProfile
    sales = _credited_by_month(c)
    tg = {(t.staff_id, t.year, t.month): t.amount for t in MonthlyTarget.objects.filter(_staff_q(c))
          if (t.year, t.month) in set(months(c.d_from, c.d_to))}
    keys = set(tg) | {k for k in sales if (k[1], k[2]) in set(months(c.d_from, c.d_to))}
    sq = StaffProfile.objects.filter(pk__in={k[0] for k in keys}).select_related("user__outlet")
    if c.outlet_ids is not None:
        sq = sq.filter(user__outlet_id__in=c.outlet_ids)
    staff = {s.pk: s for s in sq}
    rows = []
    for k in sorted(keys, key=lambda k: (k[1], k[2], getattr(getattr(staff.get(k[0]), "user", None), "name", ""))):
        s = staff.get(k[0])
        if not s:
            continue
        t, a = tg.get(k), sales.get(k, Z)
        rows.append({"month": f"{k[1]}-{k[2]:02d}", "staff": s.user.name, "outlet": getattr(s.user.outlet, "name", ""),
                     "target": t, "sales": a, "achieved": pct(a, t) if t else None, "gap": (t - a) if t and a < t else Z,
                     "met": ("Yes" if a >= t else "No") if t else "No target"})
    return Table([Col("month", "Month"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("target", "Target", "money"),
                  Col("sales", "Received (credited)", "money"), Col("achieved", "Achieved %", "pct"), Col("gap", "Short by", "money"),
                  Col("met", "Target met")], rows)


@report("staff_commission", "Staff & payroll", "Staff Commission Report", caps=PAY, all_caps=PAY, filters="dros")
def staff_commission(c):
    from compensation.models import CommissionStatement
    want = set(months(c.d_from, c.d_to))
    rows = []
    for s in CommissionStatement.objects.filter(_staff_q(c)).select_related("staff__user__outlet").order_by("year", "month", "staff__user__name"):
        if (s.year, s.month) not in want:
            continue
        rows.append({"month": f"{s.year}-{s.month:02d}", "staff": s.staff.user.name, "outlet": getattr(s.staff.user.outlet, "name", ""),
                     "sales": s.monthly_sales, "target": s.target, "met": "Yes" if s.target_achieved else "No",
                     "factor": s.applicable_factor, "days": s.actual_days, "normal": s.normal_commission,
                     "commission": s.commission, "tl": s.tl_override, "sp": s.service_points, "status": s.get_status_display()})
    return Table([Col("month", "Month"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("sales", "Monthly sales", "money"),
                  Col("target", "Target", "money"), Col("met", "Target met"), Col("factor", "Factor", "num"),
                  Col("days", "Days counted", "num"), Col("normal", "Commission before factor", "money"),
                  Col("commission", "Commission", "money"), Col("tl", "Team leader override", "money"),
                  Col("sp", "Service points", "num", True), Col("status", "Status")], rows,
                 notes=["From the monthly commission statements (Payroll → run commission for the month first)."])


@report("extra_bonus", "Staff & payroll", "Extra Sales Bonus Report", caps=PAY, all_caps=PAY, filters="dros",
        desc="Bonuses, incentives and allowances added on top of commission, by month.")
def extra_bonus(c):
    from compensation.models import PayItem
    want = set(months(c.d_from, c.d_to))
    rows = []
    for p in PayItem.objects.filter(kind__in=["BONUS", "ALLOWANCE"]).filter(_staff_q(c)) \
            .select_related("staff__user__outlet", "created_by").order_by("year", "month"):
        if (p.year, p.month) not in want:
            continue
        rows.append({"month": f"{p.year}-{p.month:02d}", "staff": p.staff.user.name, "outlet": getattr(p.staff.user.outlet, "name", ""),
                     "kind": p.get_kind_display(), "label": p.label, "amount": p.amount, "by": getattr(p.created_by, "name", "")})
    return Table([Col("month", "Month"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("kind", "Type"),
                  Col("label", "What for"), Col("amount", "Amount", "money"), Col("by", "Added by")], rows)


@report("staff_leave", "Staff & payroll", "Staff Leave Report", caps=HR, all_caps=HR_ALL, filters="dros")
def staff_leave(c):
    from workforce.models import LeaveRequest
    qs = LeaveRequest.objects.filter(starts__lte=c.d_to, ends__gte=c.d_from).filter(_staff_q(c)) \
        .select_related("staff__user__outlet", "leave_type", "decided_by").order_by("starts")
    rows = [{"staff": l.staff.user.name, "outlet": getattr(l.staff.user.outlet, "name", ""), "type": l.leave_type.name,
             "from": l.starts, "to": l.ends, "days": l.days, "status": l.get_status_display(), "reason": l.reason,
             "decided_by": getattr(l.decided_by, "name", ""), "applied": local(l.created_at)} for l in qs]
    return Table([Col("staff", "Staff"), Col("outlet", "Outlet"), Col("type", "Leave type"), Col("from", "From", "date"),
                  Col("to", "To", "date"), Col("days", "Days", "num", True), Col("status", "Status"), Col("reason", "Reason"),
                  Col("decided_by", "Decided by"), Col("applied", "Applied", "datetime")], rows)


@report("payroll", "Staff & payroll", "Payroll Report", caps=PAY, all_caps=PAY, filters="dros")
def payroll(c):
    from compensation.models import Payslip
    want = set(months(c.d_from, c.d_to))
    rows = []
    for p in Payslip.objects.filter(_staff_q(c)).select_related("staff__user__outlet").order_by("year", "month", "staff__user__name"):
        if (p.year, p.month) not in want:
            continue
        st = p.statutory or {}

        def g(*keys):
            for k in keys:
                if k in st:
                    v = st[k]
                    return Decimal(str(v if not isinstance(v, dict) else v.get("amount", 0)))
            return Z
        rows.append({"month": f"{p.year}-{p.month:02d}", "staff": p.staff.user.name, "outlet": getattr(p.staff.user.outlet, "name", ""),
                     "gross": p.gross, "epf_ee": g("epf_employee", "epf_ee"), "socso_ee": g("socso_employee") + g("skbbk_employee"),
                     "eis_ee": g("eis_employee", "eis_ee"), "pcb": g("pcb"), "deductions": p.deductions, "net": p.net,
                     "epf_er": g("epf_employer", "epf_er"), "socso_er": g("socso_employer", "socso_er"),
                     "eis_er": g("eis_employer", "eis_er"), "hrd": g("hrd_levy"), "cost": p.employer_cost,
                     "published": "Yes" if p.published_at else "Draft"})
    return Table([Col("month", "Month"), Col("staff", "Staff"), Col("outlet", "Outlet"), Col("gross", "Gross pay", "money"),
                  Col("epf_ee", "EPF (employee)", "money"), Col("socso_ee", "SOCSO (employee)", "money"),
                  Col("eis_ee", "EIS (employee)", "money"), Col("pcb", "PCB / MTD", "money"), Col("deductions", "Total deductions", "money"),
                  Col("net", "Net pay", "money"), Col("epf_er", "EPF (employer)", "money"), Col("socso_er", "SOCSO (employer)", "money"),
                  Col("eis_er", "EIS (employer)", "money"), Col("hrd", "HRD levy", "money"), Col("cost", "Employer cost", "money"),
                  Col("published", "Payslip")], rows)
