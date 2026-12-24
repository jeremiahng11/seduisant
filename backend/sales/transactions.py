"""Transaction history: every payment and refund, newest first, scoped to what the caller may see.

GET /api/transactions        staff (HQ/Accounts: all outlets · manager/front desk: own outlet)
GET /api/me/transactions     the signed-in client's own payments and refunds
Filters: from, to (YYYY-MM-DD), outlet, kind (PAYMENT|REFUND), method, channel, q (invoice / client / phone)
Paging: limit, offset.  ?export=csv streams the filtered list as a spreadsheet (logged).
"""
import csv
from datetime import date

from django.db.models import CharField, DecimalField, F, Q, Sum, Value
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core import audit
from core.errors import BusinessError
from core.models import Role
from sales.models import Payment, Refund

COLS = ["kind", "id", "at", "amount", "method", "invoice_id", "invoice_code", "outlet_id", "outlet_name",
        "client_name", "client_phone", "channel", "currency", "by_name", "note"]


def _filters(params, prefix="invoice__"):
    q = Q()
    try:
        if params.get("from"):
            q &= Q(at__date__gte=date.fromisoformat(params["from"]))
        if params.get("to"):
            q &= Q(at__date__lte=date.fromisoformat(params["to"]))
    except ValueError:
        raise BusinessError("bad_date", "Dates must be YYYY-MM-DD")
    if params.get("outlet"):
        q &= Q(**{prefix + "outlet_id": params["outlet"]})
    if params.get("channel"):
        q &= Q(**{prefix + "channel": params["channel"]})
    if params.get("method"):
        q &= Q(method=params["method"])
    if params.get("q"):
        t = params["q"].strip()
        q &= (Q(**{prefix + "code__icontains": t}) | Q(**{prefix + "client__user__name__icontains": t})
              | Q(**{prefix + "client__user__phone__icontains": t}))
    return q


def _scope(user):
    """Return a Q limiting invoices the user may see, or raise."""
    if user.role == Role.CLIENT:
        return Q(invoice__client__user=user)
    if user.has_cap("reports.group") or user.has_cap("bookings.all"):
        return Q()
    if user.has_cap("bookings.outlet") and user.outlet_id:      # outlet desk / manager; not every staff member
        return Q(invoice__outlet_id=user.outlet_id)
    raise BusinessError("forbidden", "You don't have access to transactions", 403)


def _rows(user, params):
    scope, flt = _scope(user), _filters(params)
    kind = (params.get("kind") or "").upper()
    common = dict(invoice_code=F("invoice__code"), outlet_id=F("invoice__outlet_id"),
                  outlet_name=F("invoice__outlet__name"), client_name=F("invoice__client__user__name"),
                  client_phone=F("invoice__client__user__phone"), channel=F("invoice__channel"),
                  currency=F("invoice__currency"))
    pays = (Payment.objects.filter(scope, flt).exclude(method=Payment.Method.PACKAGE)
            .annotate(kind=Value("PAYMENT", output_field=CharField()), by_name=F("invoice__created_by__name"),
                      note=F("provider_ref"), **common).values(*COLS))
    refs = (Refund.objects.filter(scope, flt)
            .annotate(kind=Value("REFUND", output_field=CharField()), by_name=F("authorised_by__name"),
                      note=F("reason"), **common).values(*COLS))
    totals = {
        "payments": (pays.aggregate(s=Sum("amount"))["s"] or 0) if kind != "REFUND" else 0,
        "refunds": (refs.aggregate(s=Sum("amount"))["s"] or 0) if kind != "PAYMENT" else 0,
    }
    totals["net"] = totals["payments"] - totals["refunds"]
    if kind == "PAYMENT":
        qs = pays.order_by("-at")
    elif kind == "REFUND":
        qs = refs.order_by("-at")
    else:
        qs = pays.union(refs, all=True).order_by("-at")
    return qs, totals


def _respond(request):
    p = request.query_params
    qs, totals = _rows(request.user, p)
    if p.get("export") == "csv":
        audit.log("transactions.export", entity="Transactions", after={k: v for k, v in p.items()})
        return _csv(qs)
    limit = min(int(p.get("limit", 50)), 500)
    offset = max(int(p.get("offset", 0)), 0)
    rows = list(qs[offset:offset + limit])
    for r in rows:
        r["signed_amount"] = -r["amount"] if r["kind"] == "REFUND" else r["amount"]
    return Response({"count": qs.count(), "results": rows,
                     "totals": {k: str(v) for k, v in totals.items()}})


class _Echo:
    def write(self, value):
        return value


def _csv(qs):
    w = csv.writer(_Echo())
    head = ["Date", "Time", "Type", "Invoice", "Outlet", "Client", "Phone", "Channel", "Method", "Currency",
            "Amount", "By", "Note"]

    def gen():
        yield "﻿" + w.writerow(head)
        for r in qs[:50000].iterator() if hasattr(qs, "iterator") else qs[:50000]:
            at = timezone.localtime(r["at"])
            amt = -r["amount"] if r["kind"] == "REFUND" else r["amount"]
            yield w.writerow([f"{at:%Y-%m-%d}", f"{at:%H:%M}", r["kind"].title(), r["invoice_code"], r["outlet_name"],
                              r["client_name"] or "Walk-in", r["client_phone"] or "", r["channel"], r["method"],
                              r["currency"], f"{amt:.2f}", r["by_name"] or "", r["note"] or ""])
    resp = StreamingHttpResponse(gen(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="transactions-{timezone.localdate():%Y%m%d}.csv"'
    return resp


@api_view(["GET"])
def transactions(request):
    if request.user.role == Role.CLIENT:
        raise BusinessError("forbidden", "Staff only", 403)
    return _respond(request)


@api_view(["GET"])
def my_transactions(request):
    if request.user.role != Role.CLIENT:
        raise BusinessError("forbidden", "Clients only", 403)
    return _respond(request)
