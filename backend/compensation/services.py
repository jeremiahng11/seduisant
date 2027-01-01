"""Commission & Service Point calculation.

Rules (from Séduisant):
1. Target achieved      -> normal applicable rates.
2. Target not achieved  -> 50% of normal entitlement (TARGET_NOT_ACHIEVED_FACTOR).
3. UL / MC              -> prorated by actual calendar days worked.

    Commission    = Monthly Sales × Applicable Rate × (Actual Calendar Days ÷ Total Calendar Days)
    Service Point = Normal SP Entitlement × Applicable % × (Actual Calendar Days ÷ Total Calendar Days)

Example: target 20,000; sales 18,000; rate 5% -> 2.5%; MC 2 of 30 days
    18,000 × 2.5% × 28/30 = RM 420.00
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from django.utils import timezone
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q, Sum

from core import conf

TWO = Decimal("0.01")


def money(x):
    return Decimal(x).quantize(TWO, rounding=ROUND_HALF_UP)


@dataclass
class CommissionInput:
    monthly_sales: Decimal
    normal_commission: Decimal            # sum of sales × applicable normal rate per line
    normal_service_points: Decimal        # sum of SP of dual-confirmed treatments
    target: Decimal | None
    total_days: int
    prorate_days: Decimal                 # UL + MC calendar days in the month
    factor_if_missed: Decimal = field(default_factory=lambda: Decimal("0.5"))


@dataclass
class CommissionResult:
    target_achieved: bool
    applicable_factor: Decimal
    actual_days: Decimal
    commission: Decimal
    service_points: Decimal


def calculate(inp: CommissionInput) -> CommissionResult:
    """Pure formula — no database access, so it is easy to test and audit."""
    achieved = inp.target is None or inp.monthly_sales >= inp.target
    factor = Decimal("1") if achieved else inp.factor_if_missed
    actual = max(Decimal(inp.total_days) - Decimal(inp.prorate_days), Decimal("0"))
    ratio = actual / Decimal(inp.total_days)
    return CommissionResult(
        target_achieved=achieved,
        applicable_factor=factor,
        actual_days=actual,
        commission=money(inp.normal_commission * factor * ratio),
        service_points=money(inp.normal_service_points * factor * ratio),
    )


# ---------------- Sales-target plan (Rate A + Rate B) ----------------
def plan_for(staff):
    from compensation.models import CommissionPlan
    p = CommissionPlan.objects.filter(staff=staff).first()
    if p is None:
        p = CommissionPlan.objects.filter(staff__isnull=True).first()
    return p if p is not None and p.active else None


def tier_rate(tiers, sales):
    """Rate B % for her total sales: the tier it falls in (from ≤ sales < to); above the last tier, the last tier's
    rate; below the first tier, nothing."""
    rows = sorted(((Decimal(str(t["from"])), Decimal(str(t["to"])) if t.get("to") not in (None, "") else None,
                    Decimal(str(t["rate"]))) for t in (tiers or [])), key=lambda x: x[0])
    for lo, hi, r in rows:
        if sales >= lo and (hi is None or sales < hi):
            return r
    return rows[-1][2] if rows and sales >= rows[-1][0] else Decimal("0")


def plan_commission(valid, target, rate_below, rate_achieved, tiers, salon=None):
    """(rate A amount, rate B amount, achieved, tier rate). Pure, for the calculator and tests.
    Qualification uses Total Valid Sales (incl. items with their own rate that count towards targets); the rates are
    applied to Commissionable Salon Sales (normal-commission items only).
    Example: target 18,000, valid 20,000, salon 17,000 → A 17,000 × 5% = 850; B 17,000 × 1% = 170."""
    valid = Decimal(str(valid))
    salon = valid if salon is None else Decimal(str(salon))
    if target is not None and Decimal(str(target)) > 0 and valid < Decimal(str(target)):
        return money(salon * Decimal(str(rate_below)) / 100), Decimal("0.00"), False, Decimal("0")
    tr = tier_rate(tiers, valid)
    return money(salon * Decimal(str(rate_achieved)) / 100), money(salon * tr / 100), True, tr


def line_item(line):
    return line.service or line.package or line.product


def item_treatment(line):
    """(counts towards targets, mode, own rate) for an invoice line. Other charges: normal, counted."""
    it = line_item(line)
    if it is None:
        return True, "NORMAL", None
    return it.counts_to_target, it.commission_mode, it.own_commission_rate


# ---------------- Rate resolution ----------------
def resolve_rate(staff, line, on: date):
    """Individual > Group > Standard. Within a scope: this exact item > this item type > any item."""
    from compensation.models import CommissionRule as R

    date_q = (Q(valid_from__isnull=True) | Q(valid_from__lte=on)) & (Q(valid_to__isnull=True) | Q(valid_to__gte=on))
    who_q = Q(scope=R.Scope.STANDARD) | Q(scope=R.Scope.INDIVIDUAL, staff=staff)
    if staff.commission_group_id:
        who_q |= Q(scope=R.Scope.GROUP, group_id=staff.commission_group_id)
    item_type = line.item_type
    if item_type == "CUSTOM":
        if not (line.package_id or line.service_id):
            return None   # free-text invoice lines earn no commission
        item_type = "PACKAGE"   # a payment towards a package balance from the previous system: package rates
    item_field = f"{item_type.lower()}_id"
    item_id = getattr(line, item_field)
    best, best_rank = None, None
    for r in R.objects.filter(date_q & who_q):
        if r.item_type == R.ItemType.ANY:
            item_rank = 2
        elif r.item_type != item_type:
            continue
        elif getattr(r, item_field):
            if getattr(r, item_field) != item_id:
                continue
            item_rank = 0
        else:
            item_rank = 1
        scope_rank = {R.Scope.INDIVIDUAL: 0, R.Scope.GROUP: 1, R.Scope.STANDARD: 2}[r.scope]
        rank = (scope_rank, item_rank)
        if best_rank is None or rank < best_rank:
            best, best_rank = r, rank
    return Decimal(best.rate_percent) if best else Decimal("0")


def month_bounds(year, month):
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def prorate_days(staff, year, month):
    """Calendar days in the month covered by approved leave whose type prorates commission (UL, MC)."""
    from workforce.models import LeaveRequest
    first, last = month_bounds(year, month)
    total = Decimal("0")
    for lr in LeaveRequest.objects.filter(staff=staff, status=LeaveRequest.Status.APPROVED,
                                          leave_type__prorates_commission=True, starts__lte=last, ends__gte=first):
        if lr.half_day:
            total += Decimal("0.5")
            continue
        s, e = max(lr.starts, first), min(lr.ends, last)
        total += Decimal((e - s).days + 1)
    return total


def credited_amounts(start, end, staff_ids=None):
    """Commission is earned on money actually received, not on what was invoiced.
    Yields (staff_id, line, amount, when) for every payment received in [start, end) — split over the invoice's
    lines by value and over the staff credited on each line by share — and, negatively, for every refund in the
    period. Unpaid balances (e.g. the rest of a package paid in instalments) earn nothing until they're paid.
    Payments with a package session (no money changes hands) earn nothing."""
    from sales.models import LineCredit, Payment, RefundLine
    from django.db.models import Prefetch
    cq = LineCredit.objects.all() if staff_ids is None else LineCredit.objects.filter(staff_id__in=staff_ids)
    pays = (Payment.objects.filter(at__gte=start, at__lt=end).exclude(method=Payment.Method.PACKAGE)
            .select_related("invoice").prefetch_related(Prefetch("invoice__lines__credits", queryset=cq),
                                                        "invoice__lines__service"))
    if staff_ids is not None:
        pays = pays.filter(invoice__lines__credits__staff_id__in=staff_ids).distinct()
    for p in pays:
        inv = p.invoice
        lines = list(inv.lines.all())
        gross = sum((l.unit_price * l.qty for l in lines), Decimal("0"))
        if not gross:
            continue
        for l in lines:
            if l.service_id and l.service.is_deposit:
                continue        # a deposit earns commission when it's used on the treatment invoice, not now
            part = p.amount * (l.unit_price * l.qty) / gross
            for c in l.credits.all():
                yield c.staff_id, l, part * c.share / Decimal("100"), p.at
    rls = (RefundLine.objects.filter(refund__at__gte=start, refund__at__lt=end)
           .select_related("refund", "line__invoice", "line__service").prefetch_related(Prefetch("line__credits", queryset=cq)))
    for rl in rls:
        if rl.line.service_id and rl.line.service.is_deposit:
            continue
        for c in rl.line.credits.all():
            yield c.staff_id, rl.line, -(rl.amount * c.share / Decimal("100")), rl.refund.at


def _month_window(year, month):
    from datetime import datetime, time as _t
    first, last = month_bounds(year, month)
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.combine(first, _t.min), tz),
            timezone.make_aware(datetime.combine(last + timedelta(days=1), _t.min), tz))


def staff_sales_lines(staff, year, month):
    """(line, credited_amount, when) for money received (less refunds) in the month on lines credited to her."""
    start, end = _month_window(year, month)
    for sid, line, amount, when in credited_amounts(start, end, [staff.pk]):
        if sid == staff.pk:
            yield line, amount, when


def compute_statement(staff, year, month, save=True):
    from bookings.models import AppointmentItem
    from compensation.models import CommissionStatement, MonthlyTarget

    first, last = month_bounds(year, month)
    plan = plan_for(staff)
    sales = Decimal("0")        # Total Valid Sales (target qualification)
    salon = Decimal("0")        # Commissionable Salon Sales (Rate A / B amounts)
    indep_sales = indep = Decimal("0")
    normal = Decimal("0")
    lines = []
    for line, amount, when in staff_sales_lines(staff, year, month):
        counts, mode, own = item_treatment(line)
        if counts:
            sales += amount
        kind = "normal"
        if mode == "OWN":
            rate = Decimal(str(own or 0))
            indep_sales += amount
            indep += amount * rate / Decimal("100")
            kind = "own rate"
        elif mode == "NONE":
            rate, kind = Decimal("0"), "no commission"
        else:
            rate = resolve_rate(staff, line, timezone.localtime(when).date())
            if rate is None:
                if plan is None and not counts:
                    continue
                rate = Decimal("0")             # the sales-target plan counts every credited sale
            salon += amount
            normal += amount * rate / Decimal("100")     # item-rate commission (paid only when no plan applies)
        lines.append({"line": line.pk, "invoice": line.invoice.code, "item": str(line_item(line) or line.description or ""),
                      "amount": str(money(amount)), "rate": None if rate is None else str(rate), "kind": kind,
                      "counts_to_target": counts, "date": timezone.localtime(when).date().isoformat(), "refund": amount < 0})

    sp = (AppointmentItem.objects.filter(sp_status=AppointmentItem.SPStatus.ELIGIBLE,
                                         sp_verified_at__date__gte=first, sp_verified_at__date__lte=last)
          .filter(Q(appointment__performer=staff) | Q(appointment__performer__isnull=True, appointment__therapist=staff))
          .aggregate(s=Sum("service_points"))["s"] or Decimal("0"))
    target = MonthlyTarget.objects.filter(staff=staff, year=year, month=month).values_list("amount", flat=True).first()
    pdays = prorate_days(staff, year, month)
    total_days = (last - first).days + 1
    if target is None and plan is not None and plan.default_target:
        target = plan.default_target
    res = calculate(CommissionInput(sales, normal, sp, target, total_days, pdays,
                                    conf.get_decimal("TARGET_NOT_ACHIEVED_FACTOR")))
    # Service points: 100% of the normal entitlement when the target is reached, else the plan's % (not prorated)
    sp_below = plan.sp_below if plan is not None else conf.get_decimal("SP_BELOW_TARGET_PERCENT")
    sp_pts = money(sp if res.target_achieved else sp * Decimal(str(sp_below)) / 100)
    com_a = com_b = None
    commission, formula = res.commission, f"{money(normal)} × {res.applicable_factor} × ({res.actual_days} ÷ {total_days})"
    if plan is not None:
        com_a, com_b, achieved, tr = plan_commission(sales, target, plan.rate_below, plan.rate_achieved, plan.tiers, salon)
        commission = money(com_a + com_b)
        res.target_achieved = achieved
        sp_pts = money(sp if achieved else sp * Decimal(str(plan.sp_below)) / 100)
        formula = (f"Valid sales {money(sales)} vs target {money(target) if target else '—'}: "
                   f"Rate A {money(salon)} × {plan.rate_achieved if achieved else plan.rate_below}% = {com_a}"
                   + (f"; Rate B {money(salon)} × {tr}% = {com_b}" if com_b else ""))
    indep = money(indep)
    if indep:
        commission = money(commission + indep)
        formula += f"; own-rate items {money(indep_sales)} → {indep}"

    tl = Decimal("0")
    if staff.is_team_leader and staff.tl_override_enabled and staff.tl_override_rate:
        team_sales = sum((amt for m in staff.team.all() for _, amt, _w in staff_sales_lines(m, year, month)), Decimal("0"))
        tl = money(team_sales * staff.tl_override_rate / Decimal("100"))

    data = dict(monthly_sales=money(sales), target=target, target_achieved=res.target_achieved,
                applicable_factor=res.applicable_factor, total_days=total_days, prorate_days=pdays,
                actual_days=res.actual_days, normal_commission=money(normal), commission=commission,
                normal_service_points=money(sp), service_points=sp_pts, tl_override=tl,
                commission_a=com_a, commission_b=com_b,
                salon_sales=money(salon), independent_sales=money(indep_sales), independent_commission=indep,
                breakdown={"lines": lines, "basis": "payments received (unpaid balances excluded)",
                           "plan": "sales target (Rate A + Rate B)" if plan is not None else "item rates",
                           "formula": formula,
                           "sp_formula": f"{money(sp)} × {'100' if res.target_achieved else sp_below}%"})
    if not save:
        return data
    st, _ = CommissionStatement.objects.update_or_create(staff=staff, year=year, month=month, defaults=data)
    return st


def previous_month(today=None):
    from django.utils import timezone
    today = today or timezone.localdate()
    d = today.replace(day=1) - timedelta(days=1)
    return d.year, d.month



# ---------------- Manager (outlet) commission ----------------
def outlet_sales(outlet_id, start, end, exclude_staff=None):
    """(valid, salon) customer payments received at the outlet in [start, end), less refunds. Valid = items counting
    towards targets; salon = normal-commission items. Deposits count when used; package sessions aren't money.
    exclude_staff: also return her own credited (valid, salon) at the outlet."""
    from sales.models import Payment, RefundLine
    valid = salon = Decimal("0")

    def add(line, amt):
        nonlocal valid, salon
        counts, mode, _own = item_treatment(line)
        if counts:
            valid += amt
        if mode == "NORMAL":
            salon += amt

    pays = (Payment.objects.filter(at__gte=start, at__lt=end, invoice__outlet_id=outlet_id)
            .exclude(method=Payment.Method.PACKAGE).select_related("invoice")
            .prefetch_related("invoice__lines__service", "invoice__lines__product", "invoice__lines__package"))
    for p in pays:
        lines = list(p.invoice.lines.all())
        gross = sum((l.unit_price * l.qty for l in lines), Decimal("0"))
        if not gross:
            continue
        for l in lines:
            if l.service_id and l.service.is_deposit:
                continue
            add(l, p.amount * (l.unit_price * l.qty) / gross)
    for rl in RefundLine.objects.filter(refund__at__gte=start, refund__at__lt=end, line__invoice__outlet_id=outlet_id) \
            .select_related("line__service", "line__product", "line__package"):
        if not (rl.line.service_id and rl.line.service.is_deposit):
            add(rl.line, -rl.amount)
    return valid, salon


def manager_rate(base_rate, tiers, achievement):
    """The tier whose achievement band (from ≤ % < to) holds her outlet's achievement; above the last tier, the last
    tier's rate; otherwise the base rate."""
    if achievement is not None:
        rows = sorted(((Decimal(str(t["from"])), Decimal(str(t["to"])) if t.get("to") not in (None, "") else None,
                        Decimal(str(t["rate"]))) for t in (tiers or [])), key=lambda x: x[0])
        for lo, hi, r in rows:
            if achievement >= lo and (hi is None or achievement < hi):
                return r
        if rows and achievement >= rows[-1][0]:
            return rows[-1][2]
    return Decimal(str(base_rate))


def compute_manager_statement(staff, year, month, save=True):
    from compensation.models import ManagerCommission, ManagerCommissionStatement
    mc = ManagerCommission.objects.filter(staff=staff, active=True).select_related("outlet").first()
    if mc is None:
        return None
    start, end = _month_window(year, month)
    o_sales, o_salon = outlet_sales(mc.outlet_id, start, end)     # valid sales set achievement; salon sales are paid on
    personal = Decimal("0")
    if mc.kind == "B":      # her own normal-commission sales at the outlet
        personal = sum((amt for sid, line, amt, _w in credited_amounts(start, end, [staff.pk])
                        if sid == staff.pk and line.invoice.outlet_id == mc.outlet_id and item_treatment(line)[1] == "NORMAL"),
                       Decimal("0"))
    base = max(o_salon - personal, Decimal("0")) if mc.kind == "B" else o_salon
    ach = (money(o_sales * 100 / mc.target) if mc.target else None)
    rate = manager_rate(mc.rate, mc.tiers, ach)
    data = dict(outlet=mc.outlet, kind=mc.kind, outlet_sales=money(o_sales), salon_sales=money(o_salon), personal_sales=money(personal),
                base=money(base), target=mc.target, achievement=ach, rate=rate, commission=money(base * rate / 100))
    if not save:
        return data
    st = ManagerCommissionStatement.objects.filter(staff=staff, year=year, month=month).first()
    if st is not None and st.status == ManagerCommissionStatement.Status.APPROVED:
        return st
    st, _ = ManagerCommissionStatement.objects.update_or_create(staff=staff, year=year, month=month, defaults=data)
    return st
