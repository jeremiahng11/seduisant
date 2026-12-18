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


# ---------------- Rate resolution ----------------
def resolve_rate(staff, line, on: date):
    """Individual > Group > Standard. Within a scope: this exact item > this item type > any item."""
    from compensation.models import CommissionRule as R

    date_q = (Q(valid_from__isnull=True) | Q(valid_from__lte=on)) & (Q(valid_to__isnull=True) | Q(valid_to__gte=on))
    who_q = Q(scope=R.Scope.STANDARD) | Q(scope=R.Scope.INDIVIDUAL, staff=staff)
    if staff.commission_group_id:
        who_q |= Q(scope=R.Scope.GROUP, group_id=staff.commission_group_id)
    if line.item_type == "CUSTOM":
        return None   # free-text invoice lines (e.g. a balance from the old system) earn no commission
    item_field = f"{line.item_type.lower()}_id"
    item_id = getattr(line, item_field)
    best, best_rank = None, None
    for r in R.objects.filter(date_q & who_q):
        if r.item_type == R.ItemType.ANY:
            item_rank = 2
        elif r.item_type != line.item_type:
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


def staff_sales_lines(staff, year, month):
    """(line, credited_net_amount) for paid lines credited to the staff member in the month."""
    from sales.models import Invoice, LineCredit
    first, last = month_bounds(year, month)
    credits = (LineCredit.objects.filter(staff=staff, line__invoice__status=Invoice.Status.PAID,
                                         line__invoice__paid_at__date__gte=first,
                                         line__invoice__paid_at__date__lte=last)
               .select_related("line", "line__invoice"))
    for c in credits:
        net = c.line.unit_price * c.line.qty - c.line.refunded
        yield c.line, (net * c.share / Decimal("100"))


def compute_statement(staff, year, month, save=True):
    from bookings.models import AppointmentItem
    from compensation.models import CommissionStatement, MonthlyTarget

    first, last = month_bounds(year, month)
    sales = Decimal("0")
    normal = Decimal("0")
    lines = []
    for line, amount in staff_sales_lines(staff, year, month):
        rate = resolve_rate(staff, line, timezone.localtime(line.invoice.paid_at).date())
        sales += amount
        normal += amount * rate / Decimal("100")
        lines.append({"line": line.pk, "amount": str(money(amount)), "rate": str(rate)})

    sp = (AppointmentItem.objects.filter(sp_status=AppointmentItem.SPStatus.ELIGIBLE,
                                         sp_verified_at__date__gte=first, sp_verified_at__date__lte=last)
          .filter(Q(appointment__performer=staff) | Q(appointment__performer__isnull=True, appointment__therapist=staff))
          .aggregate(s=Sum("service_points"))["s"] or Decimal("0"))
    target = MonthlyTarget.objects.filter(staff=staff, year=year, month=month).values_list("amount", flat=True).first()
    pdays = prorate_days(staff, year, month)
    total_days = (last - first).days + 1
    res = calculate(CommissionInput(sales, normal, sp, target, total_days, pdays,
                                    conf.get_decimal("TARGET_NOT_ACHIEVED_FACTOR")))

    tl = Decimal("0")
    if staff.is_team_leader and staff.tl_override_enabled and staff.tl_override_rate:
        team_sales = sum((amt for m in staff.team.all() for _, amt in staff_sales_lines(m, year, month)), Decimal("0"))
        tl = money(team_sales * staff.tl_override_rate / Decimal("100"))

    data = dict(monthly_sales=money(sales), target=target, target_achieved=res.target_achieved,
                applicable_factor=res.applicable_factor, total_days=total_days, prorate_days=pdays,
                actual_days=res.actual_days, normal_commission=money(normal), commission=res.commission,
                normal_service_points=money(sp), service_points=res.service_points, tl_override=tl,
                breakdown={"lines": lines,
                           "formula": f"{money(normal)} × {res.applicable_factor} × ({res.actual_days} ÷ {total_days})"})
    if not save:
        return data
    st, _ = CommissionStatement.objects.update_or_create(staff=staff, year=year, month=month, defaults=data)
    return st


def previous_month(today=None):
    from django.utils import timezone
    today = today or timezone.localdate()
    d = today.replace(day=1) - timedelta(days=1)
    return d.year, d.month
