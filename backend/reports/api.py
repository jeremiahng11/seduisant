"""GET /api/reports — the reports you can run; GET /api/reports/<key> — run one; GET /api/reports/<key>/export — Excel."""
import io
from datetime import date, datetime
from decimal import Decimal

from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core import audit
from reports import base
from reports import accounting_reports, appointment_reports, customer_reports, hq_reports, inventory_reports, sales_reports, staff_reports  # noqa: F401  (register)


def _ser(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return timezone.localtime(v).isoformat() if timezone.is_aware(v) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def catalogue(request):
    u = request.user
    out = [{"key": r.key, "group": r.group, "title": r.title, "filters": r.filters, "desc": r.desc,
            "all_outlets": any(u.has_cap(c) for c in r.all_caps)}
           for r in base.REGISTRY.values() if r.allowed(u)]
    return Response({"groups": [g for g in base.GROUPS if any(r["group"] == g for r in out)], "reports": out})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def run_report(request, key):
    rep, ctx, t, rows, cut = base.run(request.user, key, request.query_params)
    tot = t.totals()
    return Response({"key": key, "title": rep.title, "group": rep.group, "filters": ctx.describe(),
                     "columns": [c.as_dict() for c in t.columns],
                     "rows": [{k: _ser(v) for k, v in r.items()} for r in rows], "count": len(t.rows), "truncated": cut,
                     "totals": {k: _ser(v) for k, v in tot.items()} if tot else None, "notes": t.notes})


FMT = {"money": '#,##0.00;[Red]-#,##0.00', "int": "#,##0", "num": "#,##0.00", "pct": '0.0"%"', "date": "dd/mm/yyyy",
       "datetime": "dd/mm/yyyy hh:mm"}


def to_xlsx(rep, ctx, t, user):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    ws = wb.active
    ws.title = rep.title[:31].replace("/", "-")
    ws.append([f"Séduisant — {rep.title}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([ctx.describe()])
    ws.append([f"Generated {timezone.localtime():%d %b %Y %H:%M} by {user.name}"])
    ws.append([])
    head = 5
    ws.append([c.label for c in t.columns])
    fill = PatternFill("solid", fgColor="2B2420")
    for i, c in enumerate(t.columns, 1):
        cell = ws.cell(row=head, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    widths = [max(len(c.label), 8) for c in t.columns]
    for r in t.rows:
        vals = []
        for i, c in enumerate(t.columns):
            v = r.get(c.key)
            if isinstance(v, datetime) and timezone.is_aware(v):
                v = timezone.localtime(v).replace(tzinfo=None)
            if isinstance(v, Decimal):
                v = float(v)
            vals.append(v)
            widths[i] = min(max(widths[i], len(str(v)) if v is not None else 0), 60)
        ws.append(vals)
    last = ws.max_row
    tot = t.totals()
    if tot:
        ws.append(["Total"] + [None] * (len(t.columns) - 1))
        tr = ws.max_row
        ws.cell(row=tr, column=1).font = Font(bold=True)
        for i, c in enumerate(t.columns, 1):
            if c.key in tot and last > head:
                col = get_column_letter(i)
                cell = ws.cell(row=tr, column=i, value=f"=SUM({col}{head + 1}:{col}{last})")
                cell.font = Font(bold=True)
    for i, c in enumerate(t.columns, 1):
        col = get_column_letter(i)
        ws.column_dimensions[col].width = widths[i - 1] + 2
        if c.type in FMT:
            for row in ws.iter_rows(min_row=head + 1, max_row=ws.max_row, min_col=i, max_col=i):
                row[0].number_format = FMT[c.type]
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    if t.rows:
        ws.auto_filter.ref = f"A{head}:{get_column_letter(len(t.columns))}{last}"
    for n in t.notes:
        ws.append([])
        ws.append([n])
        ws.cell(row=ws.max_row, column=1).font = Font(italic=True, color="6B7075")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export_report(request, key):
    rep, ctx, t, rows, cut = base.run(request.user, key, request.query_params, limit=200000)
    data = to_xlsx(rep, ctx, t, request.user)
    audit.log("report.export", actor=request.user, entity="Report", entity_id=key,
              after={"title": rep.title, "filters": ctx.describe(), "rows": len(t.rows)})
    name = f"Seduisant_{key}_{ctx.d_from:%Y%m%d}-{ctx.d_to:%Y%m%d}.xlsx"
    resp = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp
