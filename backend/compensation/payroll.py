"""Monthly payroll: payslips with Malaysian statutory contributions.

What counts for each contribution (EPF Act / Act 4 / Act 800 definitions of wages):
  EPF:        basic, fixed allowance, allowances/incentives, commission, bonus           (not overtime, not claims)
  SOCSO, EIS: basic, fixed allowance, allowances/incentives, commission, overtime        (not bonus, not claims)
  HRD levy:   basic + fixed allowance − unpaid leave (Malaysians only)
Unpaid leave reduces all of them. Claims are paid back as they are, with no contributions.
"""
import calendar
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from compensation import statutory as st
from compensation.models import CommissionStatement, PayItem, Payslip, SalaryProfile
from core import audit
from core.errors import BusinessError

D = Decimal
ZERO = D("0")
TWO = D("0.01")


def hrd_percent():
    from core.models import SystemSetting
    s = SystemSetting.objects.filter(key="HRD_LEVY_PERCENT").first()
    return D(str(s.value)) if s is not None else D("1")


def unpaid_leave_days(staff, year, month):
    """Approved unpaid leave days in the month (half days count 0.5)."""
    from workforce.models import LeaveRequest
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    days = ZERO
    for r in LeaveRequest.objects.filter(staff=staff, status="APPROVED", leave_type__paid=False,
                                         starts__lte=last, ends__gte=first):
        if r.starts >= first and r.ends <= last and r.days is not None:
            days += D(r.days)                       # as counted when applied (working days, half days)
        elif r.half_day or r.half:
            days += D("0.5")
        else:
            days += D((min(r.ends, last) - max(r.starts, first)).days + 1)
    return days


def build(sal: SalaryProfile, year, month):
    """Work out one payslip (not saved): lines, gross, deductions, net, statutory amounts, employer cost."""
    staff = sal.staff
    end = date(year, month, calendar.monthrange(year, month)[1])
    age = st.age_on(sal.date_of_birth, end)
    lines, notes = [], []
    earn = {k: ZERO for k in ("basic", "fixed", "allowance", "commission", "bonus", "overtime", "claims")}
    earn["basic"], earn["fixed"] = D(sal.basic_salary), D(sal.fixed_allowance)
    lines.append({"label": "Basic salary", "amount": str(earn["basic"]), "type": "earning"})
    if earn["fixed"]:
        lines.append({"label": "Fixed allowance", "amount": str(earn["fixed"]), "type": "earning"})
    stmt = CommissionStatement.objects.filter(staff=staff, year=year, month=month).first()
    if stmt and (stmt.commission or stmt.tl_override):
        earn["commission"] += D(stmt.commission) + D(stmt.tl_override or 0)
        if stmt.commission_a is not None or stmt.commission_b is not None:
            lines.append({"label": "Commission (Rate A, basic)", "amount": str(D(stmt.commission_a or 0)), "type": "earning"})
            if stmt.commission_b:
                lines.append({"label": "Extra sales bonus (Rate B)", "amount": str(D(stmt.commission_b)), "type": "earning"})
        else:
            lines.append({"label": "Commission", "amount": str(D(stmt.commission) - D(stmt.independent_commission or 0)),
                          "type": "earning"})
        if stmt.independent_commission:
            lines.append({"label": "Commission on own-rate items", "amount": str(D(stmt.independent_commission)),
                          "type": "earning"})
        if stmt.tl_override:
            lines.append({"label": "Team-leader override", "amount": str(D(stmt.tl_override)), "type": "earning"})
    from compensation.models import ManagerCommissionStatement
    mstmt = ManagerCommissionStatement.objects.filter(staff=staff, year=year, month=month).select_related("outlet").first()
    if mstmt and mstmt.commission:
        earn["commission"] += D(mstmt.commission)
        lines.append({"label": f"Manager commission ({mstmt.outlet.code}, Type {mstmt.kind})", "amount": str(D(mstmt.commission)),
                      "type": "earning"})
    unpaid, other_deductions = ZERO, ZERO
    manual_unpaid = PayItem.objects.filter(staff=staff, year=year, month=month, kind=PayItem.Kind.UNPAID_LEAVE).exists()
    ul_days = unpaid_leave_days(staff, year, month)
    if ul_days and not manual_unpaid:
        # ordinary rate of pay (Employment Act s.60I): monthly wages / 26 per day
        amt = ((earn["basic"] + earn["fixed"]) / D("26") * ul_days).quantize(TWO)
        unpaid += amt
        lines.append({"label": f"Unpaid leave ({ul_days.normalize():f} day{'s' if ul_days != 1 else ''})",
                      "amount": str(-amt), "type": "earning", "auto": True})
    bucket = {PayItem.Kind.ALLOWANCE: "allowance", PayItem.Kind.COMMISSION: "commission", PayItem.Kind.BONUS: "bonus",
              PayItem.Kind.OVERTIME: "overtime", PayItem.Kind.REIMBURSEMENT: "claims"}
    for it in PayItem.objects.filter(staff=staff, year=year, month=month).order_by("pk"):
        amt = D(it.amount)
        if it.kind == PayItem.Kind.UNPAID_LEAVE:
            unpaid += abs(amt)
            lines.append({"label": it.label or "Unpaid leave", "amount": str(-abs(amt)), "type": "earning"})
        elif it.kind == PayItem.Kind.DEDUCTION:
            other_deductions += abs(amt)
            lines.append({"label": it.label, "amount": str(abs(amt)), "type": "deduction"})
        else:
            earn[bucket[it.kind]] += amt
            lines.append({"label": it.label, "amount": str(amt), "type": "earning", "kind": it.kind})

    # lateness / leaving early (Attendance rules): only unexcused days; a deduction works like unpaid leave
    from workforce import penalty
    att_allow, att_deduct, att_lines, att_note, att_rec = penalty.payslip(sal, year, month)
    lines.extend(att_lines)
    earn["allowance"] += att_allow
    unpaid += att_deduct
    if att_note:
        notes.append(att_note)

    epf_wages = earn["basic"] + earn["fixed"] + earn["allowance"] + earn["commission"] + earn["bonus"] - unpaid
    socso_wages = earn["basic"] + earn["fixed"] + earn["allowance"] + earn["commission"] + earn["overtime"] - unpaid
    gross = sum(earn.values(), ZERO) - unpaid

    epf_ee, epf_er = st.epf(max(epf_wages, ZERO), sal.residency, age, wages_excl_bonus=epf_wages - earn["bonus"])
    category = 2 if ((age is not None and age >= 60) or sal.socso_first_insured_55_plus) else 1
    so_ee, sk_ee, so_er = st.socso(max(socso_wages, ZERO), category,
                                   skbbk=not (sal.skbbk_opted_out and sal.residency != "FOREIGN"))
    eis_applies = sal.residency != "FOREIGN" and not sal.eis_exempt and not (age is not None and age >= 60)
    eis_ee, eis_er = st.eis(max(socso_wages, ZERO)) if eis_applies else (ZERO, ZERO)
    pcb = D(sal.pcb_monthly or 0)
    hrd = st.hrd_levy(max(earn["basic"] + earn["fixed"] - unpaid, ZERO), hrd_percent()) if sal.residency == "MY" else ZERO

    for label, amt in (("EPF (KWSP) employee", epf_ee), ("SOCSO (PERKESO) employee", so_ee),
                       ("LINDUNG 24 Jam (SKBBK)", sk_ee), ("EIS (SIP) employee", eis_ee), ("PCB / MTD (tax)", pcb)):
        if amt:
            lines.append({"label": label, "amount": str(amt), "type": "deduction"})
    deductions = epf_ee + so_ee + sk_ee + eis_ee + pcb + other_deductions
    employer = epf_er + so_er + eis_er + hrd
    for label, amt in (("EPF (KWSP) employer", epf_er), ("SOCSO (PERKESO) employer", so_er),
                       ("EIS (SIP) employer", eis_er), ("HRD Corp levy", hrd)):
        if amt:
            lines.append({"label": label, "amount": str(amt), "type": "employer"})
    if sal.date_of_birth is None:
        notes.append("Date of birth missing: rates for under 60 were used.")
    if not sal.epf_no and epf_ee + epf_er:
        notes.append("EPF number missing.")
    statutory = {k: str(v) for k, v in dict(
        epf_wages=epf_wages, socso_wages=socso_wages, epf_employee=epf_ee, epf_employer=epf_er,
        socso_employee=so_ee, skbbk_employee=sk_ee, socso_employer=so_er, eis_employee=eis_ee, eis_employer=eis_er,
        pcb=pcb, hrd_levy=hrd).items()}
    statutory.update(socso_category=category, age=age, residency=sal.residency, notes=notes,
                     late_days=att_rec["late_days"], late_min=att_rec["late_min"],
                     early_days=att_rec["early_days"], early_min=att_rec["early_min"])
    return dict(lines=lines, gross=gross.quantize(TWO), deductions=deductions.quantize(TWO),
                net=(gross - deductions).quantize(TWO), statutory=statutory, employer_cost=employer.quantize(TWO))


@transaction.atomic
def run(year, month, by):
    """Create or refresh this month's draft payslips for everyone with a salary. Published ones are left alone."""
    if Payslip.objects.filter(year=year, month=month, published_at__isnull=False).exists():
        raise BusinessError("already_published", "This month's payslips are already published. Add a correction to "
                                                  "next month instead.")
    from compensation.services import compute_statement
    made = 0
    from datetime import date as _date
    month_start = _date(year, month, 1)
    # everyone working, plus staff who left this month (their last month is still paid); deleted accounts were closed
    for sal in SalaryProfile.objects.select_related("staff__user").filter(
            Q(staff__user__is_active=True) | Q(staff__last_day__gte=month_start)):
        # commission on money received this month, refreshed unless already approved
        stmt = CommissionStatement.objects.filter(staff=sal.staff, year=year, month=month).first()
        if stmt is None or stmt.status != CommissionStatement.Status.APPROVED:
            compute_statement(sal.staff, year, month, save=True)
        from compensation.services import compute_manager_statement
        compute_manager_statement(sal.staff, year, month, save=True)   # outlet commission, separate
        data = build(sal, year, month)
        Payslip.objects.update_or_create(staff=sal.staff, year=year, month=month,
                                         defaults={**data, "generated_at": timezone.now()})
        made += 1
    audit.log("payroll.run", actor=by, entity="Payroll", entity_id=f"{year}-{month:02d}", after={"payslips": made})
    return made


@transaction.atomic
def publish(year, month, by):
    from core.notify import notify
    slips = list(Payslip.objects.select_related("staff__user").filter(year=year, month=month, published_at__isnull=True))
    if not slips:
        raise BusinessError("nothing_to_publish", "Run payroll for this month first.")
    now = timezone.now()
    CommissionStatement.objects.filter(year=year, month=month, staff__in=[p.staff_id for p in slips]) \
        .update(status=CommissionStatement.Status.APPROVED)      # commission is locked with the payslips
    for p in slips:
        p.published_at = now
        p.save(update_fields=["published_at"])
        notify(p.staff.user, "payslip", f"Your payslip for {calendar.month_name[month]} {year} is ready",
               "Open My Payslips to see it and download the PDF.")
    audit.log("payroll.publish", actor=by, entity="Payroll", entity_id=f"{year}-{month:02d}",
              after={"payslips": len(slips)})
    return len(slips)


def summary(year, month):
    """Totals to pay each body this month."""
    keys = ["gross", "net", "epf_employee", "epf_employer", "socso_employee", "skbbk_employee", "socso_employer",
            "eis_employee", "eis_employer", "pcb", "hrd_levy"]
    tot = {k: ZERO for k in keys}
    rows = []
    for p in Payslip.objects.select_related("staff__user", "staff__salary").filter(year=year, month=month).order_by("staff__user__name"):
        s = p.statutory or {}
        r = {"id": p.pk, "staff": p.staff_id, "name": p.staff.user.name, "staff_code": p.staff.user.staff_code,
             "gross": str(p.gross), "net": str(p.net), "deductions": str(p.deductions),
             "employer_cost": str(p.employer_cost), "published": bool(p.published_at), "notes": s.get("notes", []),
             "paid": bool(p.paid_at), "paid_on": p.paid_on, "paid_method": p.paid_method, "paid_ref": p.paid_ref,
             "bank": getattr(getattr(p.staff, "salary", None), "bank_name", ""),
             "account_last4": getattr(getattr(p.staff, "salary", None), "bank_account_last4", "")}
        for k in keys[2:]:
            r[k] = s.get(k, "0")
        rows.append(r)
        for k in keys:
            tot[k] += D(str(r[k]))
    pay = {"EPF (KWSP)": tot["epf_employee"] + tot["epf_employer"],
           "SOCSO + LINDUNG 24 Jam (PERKESO)": tot["socso_employee"] + tot["skbbk_employee"] + tot["socso_employer"],
           "EIS (PERKESO)": tot["eis_employee"] + tot["eis_employer"], "PCB (LHDN)": tot["pcb"],
           "HRD Corp levy": tot["hrd_levy"], "Net salaries to staff": tot["net"]}
    paid_n = sum(1 for r in rows if r["paid"])
    return {"rows": rows, "totals": {k: str(v) for k, v in tot.items()}, "paid_count": paid_n,
            "unpaid_net": str(sum((D(r["net"]) for r in rows if not r["paid"]), ZERO)),
            "to_pay": {k: str(v) for k, v in pay.items()}}


PAY_METHODS = {"BANK": "Bank transfer", "CASH": "Cash", "CHEQUE": "Cheque"}


@transaction.atomic
def mark_paid(year, month, by, *, ids=None, method="BANK", ref="", paid_on=None, undo=False):
    """Record that salaries were paid (published payslips only), or undo it for a mistake. Staff are told."""
    from core.notify import notify
    qs = Payslip.objects.select_for_update().select_related("staff__user").filter(year=year, month=month)
    if ids:
        qs = qs.filter(pk__in=ids)
    if undo:
        slips = list(qs.filter(paid_at__isnull=False))
        for p in slips:
            p.paid_at = p.paid_on = p.paid_by = None
            p.paid_method = p.paid_ref = ""
            p.save(update_fields=["paid_at", "paid_on", "paid_by", "paid_method", "paid_ref"])
        audit.log("payroll.unpaid", actor=by, entity="Payroll", entity_id=f"{year}-{month:02d}",
                  after={"payslips": [p.staff.user.name for p in slips]})
        return len(slips)
    if method not in PAY_METHODS:
        raise BusinessError("bad_method", "Choose how the salaries were paid")
    if qs.filter(published_at__isnull=True).exists():
        raise BusinessError("not_published", "Publish the payslips before marking them paid.")
    slips = list(qs.filter(paid_at__isnull=True))
    if not slips:
        raise BusinessError("nothing_to_pay", "Those payslips are already marked paid.")
    now, day = timezone.now(), paid_on or timezone.localdate()
    for p in slips:
        p.paid_at, p.paid_on, p.paid_method, p.paid_ref, p.paid_by = now, day, method, (ref or "")[:80], by
        p.save(update_fields=["paid_at", "paid_on", "paid_method", "paid_ref", "paid_by"])
        notify(p.staff.user, "payslip", f"Salary for {calendar.month_name[month]} {year} paid",
               f"{currency_fmt(p.net)} by {PAY_METHODS[method].lower()} on {day:%d %b %Y}.")
    audit.log("payroll.paid", actor=by, entity="Payroll", entity_id=f"{year}-{month:02d}",
              after={"payslips": len(slips), "method": method, "ref": ref, "paid_on": str(day),
                     "net": str(sum((p.net for p in slips), ZERO))})
    return len(slips)


def currency_fmt(v):
    from core import currency
    return currency.fmt(v)
