"""Stock: balances, recording stock in / out / transfers / adjustments / treatment use, and the movement history."""
from datetime import date

from django.db.models import Q
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from catalog import stock
from catalog.models import Product, Stock, StockMovement
from core import audit
from core.errors import BusinessError
from core.models import Outlet
from core.permissions import HasCap

SEE_ALL = ("reports.group", "bookings.all", "catalog.manage")


def _all(u):
    return any(u.has_cap(c) for c in SEE_ALL)


def _outlet_filter(request, qs, field="outlet_id"):
    u = request.user
    o = request.query_params.get("outlet")
    if not _all(u):
        return qs.filter(**{field: u.outlet_id})
    return qs.filter(**{field: int(o)}) if o else qs


@api_view(["GET"])
@permission_classes([HasCap.of("stock.manage", "reports.outlet", "reports.group", "catalog.manage")])
def balances(request):
    qs = _outlet_filter(request, Stock.objects.select_related("product", "outlet")).order_by("outlet__name", "product__name")
    q = (request.query_params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(product__name__icontains=q) | Q(product__sku__icontains=q) | Q(product__brand__icontains=q))
    if request.query_params.get("low"):
        from django.db.models import F
        qs = qs.filter(quantity__lte=F("reorder_level"))
    return Response([{"id": s.pk, "product": s.product_id, "sku": s.product.sku, "name": s.product.name,
                      "brand": s.product.brand, "outlet": s.outlet_id, "outlet_name": s.outlet.name,
                      "quantity": s.quantity, "reorder_level": s.reorder_level, "low": s.quantity <= s.reorder_level,
                      "cabin": s.product.is_backbar} for s in qs[:3000]])


@api_view(["POST"])
@permission_classes([HasCap.of("stock.manage")])
def record(request):
    """{product, outlet, kind: IN|OUT|CONSUME|ADJUST|TRANSFER, qty, count (ADJUST), to_outlet (TRANSFER),
    reference, note, unit_cost}"""
    u, d = request.user, request.data
    product = Product.objects.filter(pk=d.get("product")).first()
    outlet = Outlet.objects.filter(pk=d.get("outlet") or u.outlet_id).first()
    if not product or not outlet:
        raise BusinessError("bad_request", "Choose the product and the outlet")
    if not _all(u) and outlet.pk != u.outlet_id:
        raise BusinessError("forbidden", "You can record stock for your own outlet only", 403)
    to = Outlet.objects.filter(pk=d.get("to_outlet")).first() if d.get("to_outlet") else None
    kind = str(d.get("kind", "")).upper()
    moves = stock.record(product, outlet, kind, d.get("qty"), u, to_outlet=to, count=d.get("count"),
                         reference=d.get("reference", ""), note=d.get("note", ""), unit_cost=d.get("unit_cost") or None)
    return Response({"movements": [_row(m) for m in moves]}, status=201)


@api_view(["PATCH"])
@permission_classes([HasCap.of("stock.manage")])
def reorder_level(request, pk):
    s = Stock.objects.filter(pk=pk).first()
    if not s or (not _all(request.user) and s.outlet_id != request.user.outlet_id):
        raise BusinessError("not_found", "Not found", 404)
    try:
        lvl = int(request.data.get("reorder_level"))
    except (TypeError, ValueError):
        raise BusinessError("bad_level", "Enter a whole number")
    before = s.reorder_level
    s.reorder_level = max(lvl, 0)
    s.save(update_fields=["reorder_level"])
    audit.log("stock.reorder_level", actor=request.user, outlet=s.outlet_id, entity="Stock", entity_id=s.pk,
              before={"reorder_level": before}, after={"reorder_level": s.reorder_level, "product": s.product.sku})
    return Response({"id": s.pk, "reorder_level": s.reorder_level})


def _row(m):
    return {"id": m.pk, "at": m.at, "product": m.product_id, "sku": m.product.sku, "name": m.product.name,
            "outlet": m.outlet_id, "outlet_name": m.outlet.name, "kind": m.kind, "kind_label": m.get_kind_display(),
            "quantity": m.quantity, "balance": m.balance, "other_outlet": getattr(m.other_outlet, "name", None),
            "reference": m.reference, "note": m.note, "by": getattr(m.by, "name", None),
            "unit_cost": str(m.unit_cost) if m.unit_cost is not None else None}


@api_view(["GET"])
@permission_classes([HasCap.of("stock.manage", "reports.outlet", "reports.group", "catalog.manage")])
def movements(request):
    p = request.query_params
    qs = _outlet_filter(request, StockMovement.objects.select_related("product", "outlet", "other_outlet", "by"))
    if p.get("product"):
        qs = qs.filter(product_id=p["product"])
    if p.get("kind"):
        qs = qs.filter(kind__in=p["kind"].upper().split(","))
    if p.get("from"):
        qs = qs.filter(at__date__gte=date.fromisoformat(p["from"]))
    if p.get("to"):
        qs = qs.filter(at__date__lte=date.fromisoformat(p["to"]))
    return Response([_row(m) for m in qs[:1000]])
