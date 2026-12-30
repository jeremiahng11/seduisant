"""Leave entitlements by Excel: a template listing every staff member with this year's days per leave type,
and an import that sets them (preview first). Blank cells leave that entitlement unchanged."""
import io
import re
from decimal import Decimal, InvalidOperation

from core.errors import BusinessError

FIXED = ["Staff code", "Mobile", "Name", "Outlet"]


def _types():
    from workforce.models import LeaveType
    return list(LeaveType.objects.filter(paid=True).order_by("code"))


def _staff():
    from people.models import StaffProfile
    return list(StaffProfile.objects.filter(user__is_active=True).select_related("user", "user__outlet").order_by("user__name"))


def template(year):
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.comments import Comment
    from workforce.models import LeaveEntitlement
    types = _types()
    have = {(e.staff_id, e.leave_type_id): e.days for e in LeaveEntitlement.objects.filter(year=year)}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Leave {year}"
    ws.append(FIXED + [t.code for t in types])
    for i, t in enumerate(types):
        ws.cell(1, len(FIXED) + 1 + i).comment = Comment(f"{t.name}: days entitled in {year}. Leave blank to keep as is.", "Séduisant")
    bold, fill = Font(name="Arial", bold=True), PatternFill("solid", fgColor="FFF2CC")
    for c in ws[1]:
        c.font = bold
    for sp in _staff():
        ws.append([sp.user.staff_code or "", sp.user.phone, sp.user.name, getattr(sp.user.outlet, "code", "")]
                  + [float(have[(sp.pk, t.pk)]) if (sp.pk, t.pk) in have else None for t in types])
        for i in range(len(types)):
            ws.cell(ws.max_row, len(FIXED) + 1 + i).fill = fill
    for col, w in zip("ABCD", (12, 16, 32, 10)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "E2"
    notes = wb.create_sheet("How to use")
    for line in [f"Leave entitlements for {year}.",
                 "Fill in the yellow cells: days each staff member is entitled to for each leave type (half days like 1.5 are fine).",
                 "Leave a cell blank to keep that entitlement as it is. Type 0 for none.",
                 "Staff are matched by Staff code, then Mobile, then Name. Don't change those columns.",
                 "Leave types: " + "; ".join(f"{t.code} = {t.name}" for t in types),
                 "Unpaid leave (UL) has no entitlement, so it isn't in the sheet.",
                 "Upload it in Staff Leave & Hours → Entitlements → Import. You'll see the changes before anything is saved."]:
        notes.append([line])
    notes.column_dimensions["A"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _digits(v):
    return re.sub(r"\D", "", str(v or ""))[-9:]


def run(raw, year, by, apply=False):
    import openpyxl
    from workforce import services
    from workforce.models import LeaveEntitlement
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        raise BusinessError("bad_file", "That isn't an Excel file (.xlsx). Download the template and fill it in.")
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    head = [str(h or "").strip() for h in next(rows, [])]
    types = {t.code.upper(): t for t in _types()}
    cols = {i: types[h.upper()] for i, h in enumerate(head) if h.upper() in types}
    if not cols:
        raise BusinessError("bad_file", "No leave-type columns found (e.g. AL, MC). Use the template.")
    ix = {h.lower(): i for i, h in enumerate(head)}
    staff = _staff()
    by_code = {sp.user.staff_code.strip().upper(): sp for sp in staff if sp.user.staff_code}
    by_phone = {_digits(sp.user.phone): sp for sp in staff if _digits(sp.user.phone)}
    by_name = {}
    for sp in staff:
        by_name.setdefault(sp.user.name.strip().lower(), []).append(sp)
    have = {(e.staff_id, e.leave_type_id): e.days for e in LeaveEntitlement.objects.filter(year=year)}
    changes, unmatched, errors, seen = [], [], [], set()
    g = lambda r, k: r[ix[k]] if k in ix and ix[k] < len(r) else None  # noqa: E731
    for n, r in enumerate(rows, start=2):
        if not r or all(v in (None, "") for v in r):
            continue
        code, phone, name = str(g(r, "staff code") or "").strip().upper(), g(r, "mobile"), str(g(r, "name") or "").strip()
        sp = by_code.get(code) if code else None
        sp = sp or (by_phone.get(_digits(phone)) if _digits(phone) else None)
        if sp is None and name:
            hits = by_name.get(name.lower(), [])
            sp = hits[0] if len(hits) == 1 else None
        if sp is None:
            unmatched.append({"row": n, "name": name or code or str(phone or "")})
            continue
        if sp.pk in seen:
            errors.append({"row": n, "name": sp.user.name, "error": "This staff member appears twice; only the first row is used"})
            continue
        seen.add(sp.pk)
        items, diff = [], {}
        for i, lt in cols.items():
            v = r[i] if i < len(r) else None
            if v in (None, ""):
                continue
            try:
                days = Decimal(str(v).strip()).quantize(Decimal("0.1"))
            except InvalidOperation:
                errors.append({"row": n, "name": sp.user.name, "error": f"{lt.code}: '{v}' isn't a number"})
                continue
            if days < 0 or days > 366 or days * 2 != int(days * 2):
                errors.append({"row": n, "name": sp.user.name, "error": f"{lt.code}: use whole or half days from 0 to 366"})
                continue
            old = have.get((sp.pk, lt.pk))
            if old is None or Decimal(old) != days:
                items.append({"leave_type": lt.pk, "days": days})
                diff[lt.code] = {"from": str(old) if old is not None else None, "to": str(days)}
        if diff:
            changes.append({"staff": sp.pk, "name": sp.user.name, "outlet": getattr(sp.user.outlet, "code", ""),
                            "changes": diff, "_items": items, "_sp": sp})
    if apply:
        from django.db import transaction
        with transaction.atomic():
            for c in changes:
                services.set_entitlements(c["_sp"], year, c["_items"], by=by)
    return {"year": year, "applied": apply, "staff_changed": len(changes),
            "cells_changed": sum(len(c["changes"]) for c in changes),
            "changes": [{k: v for k, v in c.items() if not k.startswith("_")} for c in changes],
            "unmatched": unmatched, "errors": errors, "types": sorted(cols[i].code for i in cols)}
