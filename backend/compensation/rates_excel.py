"""Commission rates by Excel: download a workbook filled with today's settings, change it, upload it back.

Sheets (each optional on upload — leave a sheet out, or a row unchanged, and nothing changes for it):
  Staff rates       one row per staff member: her own Rate A / Rate B / SP rates or the standard plan, and her target
  Manager commission one row per manager: Type A/B, outlet, outlet target, rate, achievement tiers
  Item rates        one row per service / package / product: counts to target, Normal / Own / None, own rate %
Upload is checked first (dry run) and saved only when every row is valid. Every change is audited.
"""
import calendar
import io
from decimal import Decimal, InvalidOperation

from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from core import audit
from core.errors import BusinessError

TIERS = 5
HEAD_FILL = PatternFill("solid", fgColor="8D571F")
EDIT_FILL = PatternFill("solid", fgColor="FFF6D6")
STAFF_HEAD = (["Staff code", "Name", "Phone", "Rates (Standard / Own)", "Monthly target (RM)",
               "Default target (RM, own rates only)", "Rate A below target %", "Rate A target reached %",
               "Service points below target %"]
              + [h for i in range(1, TIERS + 1) for h in (f"Tier {i} from (RM)", f"Tier {i} below (RM)", f"Tier {i} rate %")])
MGR_HEAD = (["Staff code", "Name", "Phone", "Manager commission (Yes / No)", "Type (A / B)", "Outlet code",
             "Outlet target (RM)", "Commission rate % (no tier)"]
            + [h for i in range(1, TIERS + 1) for h in (f"Tier {i} from (% of target)", f"Tier {i} below (%)", f"Tier {i} rate %")])
ITEM_HEAD = ["Kind", "SKU", "Name", "Counts to target (Yes / No)", "Commission (Normal / Own / None)", "Own rate %"]


def _d(v):
    return "" if v is None else (float(v) if isinstance(v, Decimal) else v)


def _tiers_cells(tiers):
    out = []
    for t in (tiers or [])[:TIERS]:
        out += [_d(Decimal(str(t["from"]))), _d(Decimal(str(t["to"]))) if t.get("to") not in (None, "") else "", _d(Decimal(str(t["rate"])))]
    return out + [""] * (TIERS * 3 - len(out))


def _head(ws, head, widths=None):
    ws.append(head)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
        c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[1].height = 45
    ws.freeze_panes = "D2"
    for i, _ in enumerate(head, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = (widths or {}).get(i, 14)


def staff_list():
    from people.models import StaffProfile
    return list(StaffProfile.objects.filter(user__is_active=True).select_related("user").order_by("user__name"))


def template(year, month):
    from catalog.models import Package, Product, Service
    from compensation.models import CommissionPlan, ManagerCommission, MonthlyTarget
    from core.models import Role
    wb = Workbook()
    # --- how to
    ws = wb.active
    ws.title = "How to"
    mname = f"{calendar.month_name[month]} {year}"
    for line in [
        "Commission rates upload",
        "",
        "1. Change the yellow cells only. Don't rename the sheets or the column headings.",
        "2. Staff rates: 'Standard' = she follows the standard plan (first row). 'Own' = her own rates from this row; "
        "an empty rate cell takes the standard plan's value.",
        f"   Monthly target = her personal target for {mname} (the month chosen when you downloaded / upload). "
        "Empty = no change.",
        "   Default target = used in months with no monthly target (own rates only).",
        "   Rate B tiers: total valid sales from ≤ sales < below, at the rate %. Leave 'below' empty on the last tier. "
        "Above the last tier the last rate applies.",
        "   The STANDARD row changes the standard plan for everyone without own rates.",
        "3. Manager commission: 'Yes' switches it on, 'No' switches it off. Type A = total outlet sales; Type B = outlet "
        "sales minus her own. Tiers are % of the outlet target achieved.",
        "4. Item rates: 'Own' needs an own rate %. 'Counts to target' = its sales count towards Rate A / B and outlet targets.",
        "5. Upload: the file is checked first and you see every change. Nothing is saved if any row has a mistake.",
    ]:
        ws.append([line])
    ws["A1"].font = Font(bold=True, size=14)
    ws.column_dimensions["A"].width = 130
    # --- staff
    ws = wb.create_sheet("Staff rates")
    _head(ws, STAFF_HEAD, {2: 24, 4: 14, 6: 16})
    plans = {p.staff_id: p for p in CommissionPlan.objects.all()}
    std = plans.get(None)
    targets = dict(MonthlyTarget.objects.filter(year=year, month=month).values_list("staff_id", "amount"))
    if std:
        ws.append(["STANDARD", "Standard plan (everyone without own rates)", "", "Standard", "", _d(std.default_target),
                   _d(std.rate_below), _d(std.rate_achieved), _d(std.sp_below)] + _tiers_cells(std.tiers))
    for sp in staff_list():
        if sp.user.role in (Role.CLIENT,):
            continue
        p = plans.get(sp.pk)
        own = p is not None and p.active
        ws.append([sp.user.staff_code or "", sp.user.name, sp.user.phone, "Own" if own else "Standard",
                   _d(targets.get(sp.pk)), _d(p.default_target) if own else "",
                   _d(p.rate_below) if own else "", _d(p.rate_achieved) if own else "", _d(p.sp_below) if own else ""]
                  + (_tiers_cells(p.tiers) if own else [""] * TIERS * 3))
    dv = DataValidation(type="list", formula1='"Standard,Own"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"D3:D{max(ws.max_row, 3) + 200}")
    _yellow(ws, 4, len(STAFF_HEAD))
    ws["E1"].comment = Comment(f"Personal sales target for {mname}", "Séduisant")
    # --- managers
    ws = wb.create_sheet("Manager commission")
    _head(ws, MGR_HEAD, {2: 24, 4: 16})
    mcs = {m.staff_id: m for m in ManagerCommission.objects.select_related("outlet")}
    for sp in staff_list():
        m = mcs.get(sp.pk)
        if m is None and sp.user.role != Role.OUTLET_MANAGER:
            continue
        ws.append([sp.user.staff_code or "", sp.user.name, sp.user.phone,
                   ("Yes" if m.active else "No") if m else "No", m.kind if m else "",
                   m.outlet.code if m else (sp.user.outlet.code if sp.user.outlet_id else ""),
                   _d(m.target) if m else "", _d(m.rate) if m else ""] + (_tiers_cells(m.tiers) if m else [""] * TIERS * 3))
    for col, f in (("D", '"Yes,No"'), ("E", '"A,B"')):
        dv = DataValidation(type="list", formula1=f, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{ws.max_row + 200}")
    _yellow(ws, 4, len(MGR_HEAD))
    # --- items
    ws = wb.create_sheet("Item rates")
    _head(ws, ITEM_HEAD, {3: 40, 4: 16, 5: 18})
    for kind, model in (("Service", Service), ("Package", Package), ("Product", Product)):
        for it in model.objects.filter(is_active=True).order_by("name"):
            ws.append([kind, it.sku, it.name, "Yes" if it.counts_to_target else "No",
                       {"NORMAL": "Normal", "OWN": "Own", "NONE": "None"}[it.commission_mode],
                       _d(it.own_commission_rate)])
    for col, f in (("D", '"Yes,No"'), ("E", '"Normal,Own,None"')):
        dv = DataValidation(type="list", formula1=f, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{ws.max_row + 200}")
    _yellow(ws, 4, len(ITEM_HEAD))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _yellow(ws, first_col, last_col):
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, min_col=first_col, max_col=last_col):
        for c in row:
            c.fill = EDIT_FILL


# ---------------- upload ----------------
class _Row:
    def __init__(self, sheet, n, cells):
        self.sheet, self.n, self.cells = sheet, n, cells

    def err(self, msg):
        return f"{self.sheet}, row {self.n}: {msg}"


def _num(v, row, what, errors):
    if v in (None, ""):
        return None
    try:
        d = Decimal(str(v).replace(",", "").replace("RM", "").replace("%", "").strip())
    except InvalidOperation:
        errors.append(row.err(f"{what} '{v}' isn't a number"))
        return None
    if d < 0:
        errors.append(row.err(f"{what} can't be negative"))
        return None
    return d.quantize(Decimal("0.01"))


def _tiers(cells, row, errors):
    out = []
    for i in range(TIERS):
        lo, hi, r = cells[i * 3: i * 3 + 3] if len(cells) >= i * 3 + 3 else (cells[i * 3:] + [None] * 3)[:3]
        if all(x in (None, "") for x in (lo, hi, r)):
            continue
        lo_d, hi_d, r_d = (_num(lo, row, f"Tier {i + 1} from", errors), _num(hi, row, f"Tier {i + 1} below", errors),
                           _num(r, row, f"Tier {i + 1} rate", errors))
        if lo_d is None or r_d is None:
            errors.append(row.err(f"Tier {i + 1} needs a 'from' and a rate"))
            continue
        if hi_d is not None and hi_d <= lo_d:
            errors.append(row.err(f"Tier {i + 1}: 'below' must be more than 'from'"))
        out.append({"from": str(lo_d), "to": str(hi_d) if hi_d is not None else "", "rate": str(r_d)})
    return sorted(out, key=lambda t: Decimal(t["from"]))


def _norm_tiers(t):
    return [{"from": str(Decimal(str(x["from"])).quantize(Decimal("0.01"))),
             "to": str(Decimal(str(x["to"])).quantize(Decimal("0.01"))) if x.get("to") not in (None, "") else "",
             "rate": str(Decimal(str(x["rate"])).quantize(Decimal("0.01")))} for x in (t or [])]


def _rows(wb, name, head):
    if name not in wb.sheetnames:
        return None
    ws = wb[name]
    it = ws.iter_rows(values_only=True)
    got = [str(h or "").strip() for h in next(it, [])]
    if got[:3] != head[:3]:
        raise BusinessError("bad_template", f"The '{name}' sheet's headings have changed. Download the template again.")
    out = []
    for n, r in enumerate(it, 2):
        cells = [(c.strip() if isinstance(c, str) else c) for c in r]
        if any(c not in (None, "") for c in cells):
            out.append(_Row(name, n, cells + [None] * (len(head) - len(cells))))
    return out


def _staff_finder():
    from people.models import StaffProfile
    sps = list(StaffProfile.objects.select_related("user").filter(user__is_active=True))
    by_code = {(s.user.staff_code or "").upper(): s for s in sps if s.user.staff_code}
    by_phone = {s.user.phone: s for s in sps}
    by_name = {}
    for s in sps:
        by_name.setdefault(s.user.name.strip().lower(), []).append(s)

    def find(code, name, phone):
        if code and str(code).upper() in by_code:
            return by_code[str(code).upper()]
        if phone and str(phone).replace(" ", "") in by_phone:
            return by_phone[str(phone).replace(" ", "")]
        hits = by_name.get(str(name or "").strip().lower(), [])
        return hits[0] if len(hits) == 1 else None
    return find


def upload(raw, year, month, by, dry_run=True):
    from catalog.models import Package, Product, Service
    from compensation.models import CommissionPlan, ManagerCommission, MonthlyTarget
    from core.models import Outlet
    try:
        wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    except Exception:
        raise BusinessError("bad_file", "That isn't an Excel (.xlsx) file. Download the template and fill it in.")
    errors, changes, ops = [], [], []
    find = _staff_finder()
    plans = {p.staff_id: p for p in CommissionPlan.objects.all()}
    std = plans.get(None)

    # ---- staff
    for row in _rows(wb, "Staff rates", STAFF_HEAD) or []:
        c = row.cells
        mode = str(c[3] or "").strip().lower()
        tiers = _tiers(list(c[9:9 + TIERS * 3]), row, errors)
        nums = {k: _num(c[i], row, STAFF_HEAD[i], errors) for k, i in
                (("target", 4), ("default_target", 5), ("rate_below", 6), ("rate_achieved", 7), ("sp_below", 8))}
        if str(c[0] or "").upper() == "STANDARD":
            if std is None:
                continue
            new = {"rate_below": nums["rate_below"] if nums["rate_below"] is not None else std.rate_below,
                   "rate_achieved": nums["rate_achieved"] if nums["rate_achieved"] is not None else std.rate_achieved,
                   "sp_below": nums["sp_below"] if nums["sp_below"] is not None else std.sp_below,
                   "default_target": nums["default_target"], "tiers": tiers or std.tiers}
            old = {"rate_below": std.rate_below, "rate_achieved": std.rate_achieved, "sp_below": std.sp_below,
                   "default_target": std.default_target, "tiers": std.tiers}
            if _diff(old, new):
                changes.append({"sheet": "Staff rates", "who": "Standard plan", "what": _diff(old, new)})
                ops.append(("plan", None, new))
            continue
        sp = find(c[0], c[1], c[2])
        if sp is None:
            errors.append(row.err(f"staff '{c[1] or c[0]}' not found (check the staff code or phone)"))
            continue
        if mode not in ("standard", "own", ""):
            errors.append(row.err("Rates must be 'Standard' or 'Own'"))
            continue
        cur = plans.get(sp.pk)
        if mode == "own":
            base = cur if cur is not None else std
            new = {"rate_below": nums["rate_below"] if nums["rate_below"] is not None else base.rate_below,
                   "rate_achieved": nums["rate_achieved"] if nums["rate_achieved"] is not None else base.rate_achieved,
                   "sp_below": nums["sp_below"] if nums["sp_below"] is not None else base.sp_below,
                   "default_target": nums["default_target"], "tiers": tiers or base.tiers, "active": True}
            old = ({"rate_below": cur.rate_below, "rate_achieved": cur.rate_achieved, "sp_below": cur.sp_below,
                    "default_target": cur.default_target, "tiers": cur.tiers, "active": cur.active} if cur else {})
            d = _diff(old, new)
            if d:
                changes.append({"sheet": "Staff rates", "who": sp.user.name, "what": ("own rates: " if not cur else "") + d})
                ops.append(("plan", sp, new))
        elif mode == "standard" and cur is not None:
            changes.append({"sheet": "Staff rates", "who": sp.user.name, "what": "back to the standard plan (own rates removed)"})
            ops.append(("plan_remove", sp, None))
        if mode == "standard" and nums["default_target"] is not None:
            errors.append(row.err("a default target needs 'Own' rates — use Monthly target instead"))
        if nums["target"] is not None:
            old_t = MonthlyTarget.objects.filter(staff=sp, year=year, month=month).values_list("amount", flat=True).first()
            if old_t != nums["target"]:
                changes.append({"sheet": "Staff rates", "who": sp.user.name,
                                "what": f"target {calendar.month_abbr[month]} {year}: {old_t or '—'} → {nums['target']}"})
                ops.append(("target", sp, nums["target"]))

    # ---- managers
    outlets = {o.code.upper(): o for o in Outlet.objects.all()}
    mcs = {m.staff_id: m for m in ManagerCommission.objects.all()}
    for row in _rows(wb, "Manager commission", MGR_HEAD) or []:
        c = row.cells
        sp = find(c[0], c[1], c[2])
        if sp is None:
            errors.append(row.err(f"staff '{c[1] or c[0]}' not found"))
            continue
        on = str(c[3] or "").strip().lower()
        cur = mcs.get(sp.pk)
        if on in ("no", "n", ""):
            if cur is not None and cur.active:
                changes.append({"sheet": "Manager commission", "who": sp.user.name, "what": "switched off"})
                ops.append(("mgr_off", cur, None))
            continue
        if on not in ("yes", "y"):
            errors.append(row.err("Manager commission must be Yes or No"))
            continue
        kind = str(c[4] or "").strip().upper()
        if kind not in ("A", "B"):
            errors.append(row.err("Type must be A or B"))
            continue
        o = outlets.get(str(c[5] or "").strip().upper())
        if o is None:
            errors.append(row.err(f"outlet code '{c[5] or ''}' not found"))
            continue
        new = {"active": True, "kind": kind, "outlet_id": o.pk, "target": _num(c[6], row, "Outlet target", errors),
               "rate": _num(c[7], row, "Commission rate", errors) or Decimal("0.00"),
               "tiers": _tiers(list(c[8:8 + TIERS * 3]), row, errors)}
        old = ({"active": cur.active, "kind": cur.kind, "outlet_id": cur.outlet_id, "target": cur.target, "rate": cur.rate,
                "tiers": cur.tiers} if cur else {})
        d = _diff(old, new)
        if d:
            changes.append({"sheet": "Manager commission", "who": sp.user.name, "what": d.replace("outlet_id", "outlet")})
            ops.append(("mgr", sp, new))

    # ---- items
    models = {"service": Service, "package": Package, "product": Product}
    item_rows = _rows(wb, "Item rates", ITEM_HEAD) or []
    skus = {}
    for kind, model in models.items():
        skus[kind] = {i.sku.upper(): i for i in model.objects.filter(sku__in=[str(r.cells[1] or "") for r in item_rows])}
    for row in item_rows:
        c = row.cells
        kind = str(c[0] or "").strip().lower()
        it = skus.get(kind, {}).get(str(c[1] or "").strip().upper())
        if it is None:
            errors.append(row.err(f"{c[0] or 'item'} SKU '{c[1] or ''}' not found"))
            continue
        counts = str(c[3] or "").strip().lower()
        mode = str(c[4] or "").strip().upper()
        if counts not in ("yes", "no", "y", "n"):
            errors.append(row.err("Counts to target must be Yes or No"))
            continue
        if mode not in ("NORMAL", "OWN", "NONE"):
            errors.append(row.err("Commission must be Normal, Own or None"))
            continue
        own = _num(c[5], row, "Own rate", errors)
        if mode == "OWN" and (own is None or own > 100):
            errors.append(row.err("'Own' needs an own rate from 0 to 100%"))
            continue
        new = {"counts_to_target": counts.startswith("y"), "commission_mode": mode,
               "own_commission_rate": own if mode == "OWN" else it.own_commission_rate}
        old = {"counts_to_target": it.counts_to_target, "commission_mode": it.commission_mode,
               "own_commission_rate": it.own_commission_rate}
        d = _diff(old, new)
        if d:
            changes.append({"sheet": "Item rates", "who": f"{it.sku} {it.name}", "what": d})
            ops.append(("item", it, new))

    res = {"dry_run": dry_run, "errors": errors[:200], "error_count": len(errors), "changes": changes[:1000],
           "change_count": len(changes), "month": f"{year}-{month:02d}"}
    if dry_run or errors:
        res["saved"] = False
        return res
    with transaction.atomic():
        for op, obj, new in ops:
            if op == "plan":
                if obj is None:
                    CommissionPlan.objects.filter(staff__isnull=True).update(**new)
                else:
                    CommissionPlan.objects.update_or_create(staff=obj, defaults=new)
            elif op == "plan_remove":
                CommissionPlan.objects.filter(staff=obj).delete()
            elif op == "target":
                MonthlyTarget.objects.update_or_create(staff=obj, year=year, month=month, defaults={"amount": new})
            elif op == "mgr_off":
                ManagerCommission.objects.filter(pk=obj.pk).update(active=False)
            elif op == "mgr":
                ManagerCommission.objects.update_or_create(staff=obj, defaults=new)
            elif op == "item":
                type(obj).objects.filter(pk=obj.pk).update(**new)
        audit.log("commission.rates_upload", actor=by, entity="CommissionPlan",
                  after={"month": res["month"], "changes": changes[:500], "count": len(changes)})
    res["saved"] = True
    return res


def _fmt(v):
    if isinstance(v, list):
        return "; ".join(f"{t['from']}{'–' + t['to'] if t.get('to') else '+'} @ {t['rate']}%" for t in v) or "none"
    if isinstance(v, Decimal):
        return str(v.normalize()) if v == v.to_integral_value() else str(v)
    return "—" if v in (None, "") else str(v)


def _diff(old, new):
    parts = []
    for k, v in new.items():
        o = old.get(k)
        if k == "tiers":
            if _norm_tiers(o) != _norm_tiers(v):
                parts.append(f"tiers {_fmt(_norm_tiers(o)) if old else '—'} → {_fmt(_norm_tiers(v))}")
            continue
        a = Decimal(str(o)) if isinstance(o, (Decimal, int, float)) and not isinstance(o, bool) else o
        b = Decimal(str(v)) if isinstance(v, (Decimal, int, float)) and not isinstance(v, bool) else v
        if a != b:
            parts.append(f"{k.replace('_', ' ')} {_fmt(o) if old else '—'} → {_fmt(v)}")
    return ", ".join(parts)
