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
    totals.update(_sales_summary(user, params, scope, pays, refs))
    if kind == "PAYMENT":
        qs = pays.order_by("-at")
    elif kind == "REFUND":
        qs = refs.order_by("-at")
    else:
        qs = pays.union(refs, all=True).order_by("-at")
    return qs, totals


# money that was already received earlier (wallet balance, deposit paid before) or never changes hands
NOT_COLLECTED = (Payment.Method.WALLET, Payment.Method.DEPOSIT, Payment.Method.PACKAGE)


def _sales_summary(user, params, scope, pays, refs):
    """Total sales (invoices dated in the range, paid or not), actual collection (payments received, not from an
    existing wallet or deposit balance), refunds, net collection and the outstanding balance on those invoices.
    Follows the same outlet / channel / search filters; method and type filters narrow the collection only."""
    from sales.models import Invoice, InvoiceLine
    iq = Q(**{k[len("invoice__"):]: v for k, v in scope.children})     # same outlet / client scope, on the invoice
    f = _filters({k: v for k, v in params.items() if k not in ("method",)}, prefix="")
    # _filters dates use `at`; invoices are dated by created_at (back-dated sales carry their sale date)
    inv_q = Q()
    for c in f.children:
        k, v = c if isinstance(c, tuple) else (None, None)
        if k is None:
            inv_q &= c
        elif k.startswith("at__"):
            inv_q &= Q(**{"created_at" + k[2:]: v})
        else:
            inv_q &= Q(**{k: v})
    invs = Invoice.objects.filter(iq, inv_q, status__in=[Invoice.Status.UNPAID, Invoice.Status.PAID])
    gross = invs.aggregate(s=Sum("total"))["s"] or 0
    # a deposit invoice isn't a sale — the treatment it's used on is
    dep = (InvoiceLine.objects.filter(invoice__in=invs, service__is_deposit=True)
           .aggregate(s=Sum(F("unit_price") * F("qty"), output_field=DecimalField()))["s"] or 0)
    owing = sum((max(t - p, 0) for t, p in invs.filter(status=Invoice.Status.UNPAID).values_list("total", "paid_amount")), 0)
    kind = (params.get("kind") or "").upper()
    coll = (pays.exclude(method__in=NOT_COLLECTED).aggregate(s=Sum("amount"))["s"] or 0) if kind != "REFUND" else 0
    refunded = (refs.aggregate(s=Sum("amount"))["s"] or 0) if kind != "PAYMENT" else 0
    return {"total_sales": gross - dep, "collection": coll, "net_collection": coll - refunded, "outstanding": owing,
            "from_balances": (pays.filter(method__in=(Payment.Method.WALLET, Payment.Method.DEPOSIT))
                              .aggregate(s=Sum("amount"))["s"] or 0) if kind != "REFUND" else 0}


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
