"""Lateness and leaving early in payroll. Only unexcused times count (approved leave, MC, or a manager's remark
ticked "excused" clear them).

Modes (Settings → Attendance rules, HR / payroll):
  NONE       count only: lates are shown on the draft payslip, no money changes
  DEDUCT     pay for the time missed: minutes × (basic + fixed allowance) ÷ 26 ÷ hours per day ÷ 60
  FIXED      a fixed amount for each unexcused late / early day
  ALLOWANCE  an attendance allowance, paid only when there are fewer than N unexcused lates in the month
DEDUCT and FIXED reduce the wages for EPF / SOCSO / EIS like unpaid leave does; the allowance is part of wages.
"""
import calendar
from datetime import date
from decimal import Decimal

from core import conf

D = Decimal
ZERO = D("0")
TWO = D("0.01")
MODES = {"NONE": "Count only (no money)", "DEDUCT": "Deduct pay for the time missed",
         "FIXED": "Fixed amount per late / early day", "ALLOWANCE": "Attendance allowance, lost after too many lates"}


def _num(key, default):
    try:
        return D(str(conf.get(key)))
    except Exception:
        return D(default)


def rules():
    mode = str(conf.get("ATTENDANCE_PENALTY_MODE") or "NONE").upper()
    return {"mode": mode if mode in MODES else "NONE", "modes": MODES,
            "count_early": str(conf.get("ATTENDANCE_PENALTY_COUNT_EARLY")).lower() in ("1", "true"),
            "hours_per_day": str(_num("ATTENDANCE_PENALTY_HOURS_PER_DAY", "8")),
            "fixed_amount": str(_num("ATTENDANCE_PENALTY_FIXED", "0")),
            "allowance_amount": str(_num("ATTENDANCE_ALLOWANCE_AMOUNT", "0")),
            "allowance_max_lates": int(_num("ATTENDANCE_ALLOWANCE_MAX_LATES", "3"))}


def month_record(staff_id, year, month):
    """Unexcused lates / early days of the month: counts and minutes, with each day for the payslip notes."""
    from workforce import attendance_day as A
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    out = {"late_days": 0, "late_min": 0, "early_days": 0, "early_min": 0, "days": []}
    for (sid, day), d in sorted(A.days([staff_id], first, last).items(), key=lambda kv: kv[0][1]):
        late = d.get("late_min") or 0
        early = d.get("early_min") or 0
        if late and not d.get("late_excused"):
            out["late_days"] += 1
            out["late_min"] += late
            out["days"].append(f"{day:%d %b} late {A.fmt_mins(late)}")
        if early and not d.get("early_excused"):
            out["early_days"] += 1
            out["early_min"] += early
            out["days"].append(f"{day:%d %b} left {A.fmt_mins(early)} early")
    return out


def payslip(sal, year, month):
    """(allowance earned, deduction, payslip lines, note) for one staff member's month."""
    from workforce import attendance_day as A
    r = rules()
    rec = month_record(sal.staff_id, year, month)
    early = r["count_early"]
    days = rec["late_days"] + (rec["early_days"] if early else 0)
    mins = rec["late_min"] + (rec["early_min"] if early else 0)
    summary = f"{rec['late_days']} late ({A.fmt_mins(rec['late_min']) if rec['late_min'] else '0m'})"
    if rec["early_days"]:
        summary += f", {rec['early_days']} left early ({A.fmt_mins(rec['early_min'])})"
    lines, allowance, deduction = [], ZERO, ZERO
    mode = r["mode"]
    if mode == "DEDUCT" and mins:
        hours = D(r["hours_per_day"]) or D("8")
        per_min = (D(sal.basic_salary) + D(sal.fixed_allowance)) / D("26") / hours / D("60")
        deduction = (per_min * mins).quantize(TWO)
        lines.append({"label": f"Lateness: time missed ({A.fmt_mins(mins)})", "amount": str(-deduction), "type": "earning",
                      "auto": True})
    elif mode == "FIXED" and days and D(r["fixed_amount"]):
        deduction = (D(r["fixed_amount"]) * days).quantize(TWO)
        lines.append({"label": f"Lateness ({days} day{'s' if days != 1 else ''} × {r['fixed_amount']})",
                      "amount": str(-deduction), "type": "earning", "auto": True})
    elif mode == "ALLOWANCE" and D(r["allowance_amount"]):
        if days < r["allowance_max_lates"]:
            allowance = D(r["allowance_amount"]).quantize(TWO)
            lines.append({"label": "Attendance allowance", "amount": str(allowance), "type": "earning", "auto": True})
        else:
            lines.append({"label": f"Attendance allowance not paid ({days} lates, limit {r['allowance_max_lates'] - 1})",
                          "amount": "0", "type": "earning", "auto": True})
    note = ""
    if rec["days"]:
        note = f"Attendance: {summary}. " + "; ".join(rec["days"][:12]) + (" …" if len(rec["days"]) > 12 else "")
    return allowance, deduction, lines, note, rec
