"""6. Inventory reports."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import F, Q

from catalog.models import Stock, StockMovement
from reports.base import STOCK, Col, Table, local, money, report

K = StockMovement.Kind
Z = Decimal("0")
ALL = ("reports.group", "catalog.manage")


def _last_costs():
    out = {}
    for m in StockMovement.objects.filter(kind=K.IN, unit_cost__isnull=False).order_by("at").values("product_id", "unit_cost"):
        out[m["product_id"]] = m["unit_cost"]
    return out


def _stock(c):
    qs = Stock.objects.filter(c.oq()).select_related("product", "outlet").order_by("outlet__name", "product__name")
    if c.q:
        qs = qs.filter(Q(product__name__icontains=c.q) | Q(product__sku__icontains=c.q) | Q(product__brand__icontains=c.q))
    return qs


def _srow(s, cost):
    unit = cost.get(s.product_id)
    return {"outlet": s.outlet.name, "sku": s.product.sku, "product": s.product.name, "brand": s.product.brand,
            "type": "Cabin" if s.product.is_backbar else "Retail", "qty": s.quantity, "reorder": s.reorder_level,
            "low": "Low" if s.quantity <= s.reorder_level else "", "cost": unit,
            "value": money(unit * s.quantity) if unit is not None else None,
            "retail": money(s.product.normal_price * s.quantity)}


SCOLS = [Col("outlet", "Outlet"), Col("sku", "SKU"), Col("product", "Product"), Col("brand", "Brand"), Col("type", "Type"),
         Col("qty", "In stock", "int", True), Col("reorder", "Reorder at", "int", False), Col("low", "Low?"),
         Col("cost", "Last cost", "money", False), Col("value", "Stock value at cost", "money"),
         Col("retail", "Stock value at normal price", "money")]


@report("stock_balance", "Inventory", "Current Stock Balance Report", caps=STOCK, all_caps=ALL, filters="roc")
def stock_balance(c):
    cost = _last_costs()
    return Table(SCOLS, [_srow(s, cost) for s in _stock(c)],
                 notes=["Cost is the last unit cost entered on a stock-in; value at cost is blank where no cost was entered."])


@report("low_stock", "Inventory", "Low Stock Report", caps=STOCK, all_caps=ALL, filters="roc")
def low_stock(c):
    cost = _last_costs()
    rows = [_srow(s, cost) for s in _stock(c).filter(quantity__lte=F("reorder_level"))]
    for r in rows:
        r["order"] = max(r["reorder"] * 2 - r["qty"], 0)
    return Table(SCOLS[:7] + [Col("order", "Suggested order", "int", True)], rows,
                 notes=["Suggested order brings stock back to twice the reorder level."])


def _moves(c, kinds):
    qs = StockMovement.objects.filter(at__gte=c.start, at__lt=c.end, kind__in=kinds).filter(c.oq()) \
        .select_related("product", "outlet", "other_outlet", "by", "invoice").order_by("at")
    if c.q:
        qs = qs.filter(Q(product__name__icontains=c.q) | Q(product__sku__icontains=c.q) | Q(reference__icontains=c.q))
    return qs


def _mrow(m):
    return {"at": local(m.at), "outlet": m.outlet.name, "sku": m.product.sku, "product": m.product.name,
            "kind": m.get_kind_display(), "in": m.quantity if m.quantity > 0 else 0, "out": -m.quantity if m.quantity < 0 else 0,
            "balance": m.balance, "other": getattr(m.other_outlet, "name", ""), "cost": m.unit_cost,
            "value": money(m.unit_cost * m.quantity) if m.unit_cost is not None else None,
            "reference": m.reference or getattr(m.invoice, "code", ""), "note": m.note, "by": getattr(m.by, "name", "")}


MCOLS = [Col("at", "When", "datetime"), Col("outlet", "Outlet"), Col("sku", "SKU"), Col("product", "Product"), Col("kind", "What"),
         Col("in", "In", "int", True), Col("out", "Out", "int", True), Col("balance", "Balance after", "int", False),
         Col("reference", "Reference"), Col("note", "Note / reason"), Col("by", "By")]


@report("stock_in_out", "Inventory", "Stock In / Stock Out Report", caps=STOCK, all_caps=ALL, filters="droc",
        desc="Stock received, sold / handed to clients, and written off.")
def stock_in_out(c):
    rows = [_mrow(m) for m in _moves(c, [K.IN, K.OUT, K.SALE, K.OPENING])]
    return Table(MCOLS[:8] + [Col("cost", "Unit cost", "money", False), Col("value", "Value", "money")] + MCOLS[8:], rows,
                 notes=["Transfers, stock counts and treatment use have their own reports."])


@report("stock_transfers", "Inventory", "Stock Transfer Report", caps=STOCK, all_caps=ALL, filters="droc")
def stock_transfers(c):
    qs = StockMovement.objects.filter(at__gte=c.start, at__lt=c.end, kind=K.TRANSFER_OUT) \
        .select_related("product", "outlet", "other_outlet", "by").order_by("at")
    if c.outlet_ids is not None:
        qs = qs.filter(Q(outlet_id__in=c.outlet_ids) | Q(other_outlet_id__in=c.outlet_ids))
    if c.q:
        qs = qs.filter(Q(product__name__icontains=c.q) | Q(product__sku__icontains=c.q) | Q(reference__icontains=c.q))
    rows = [{"at": local(m.at), "from": m.outlet.name, "to": getattr(m.other_outlet, "name", ""), "sku": m.product.sku,
             "product": m.product.name, "qty": -m.quantity, "reference": m.reference, "note": m.note,
             "by": getattr(m.by, "name", "")} for m in qs]
    return Table([Col("at", "When", "datetime"), Col("from", "From outlet"), Col("to", "To outlet"), Col("sku", "SKU"),
                  Col("product", "Product"), Col("qty", "Quantity", "int", True), Col("reference", "Reference"),
                  Col("note", "Note"), Col("by", "By")], rows)


@report("stock_adjustments", "Inventory", "Stock Adjustment Report", caps=STOCK, all_caps=ALL, filters="droc",
        desc="Stock count corrections, with the reason given.")
def stock_adjustments(c):
    rows = []
    for m in _moves(c, [K.ADJUST]):
        r = _mrow(m)
        r["change"] = m.quantity
        r["counted"] = m.balance
        rows.append(r)
    return Table([Col("at", "When", "datetime"), Col("outlet", "Outlet"), Col("sku", "SKU"), Col("product", "Product"),
                  Col("change", "Change", "int", True), Col("counted", "Counted", "int", False), Col("note", "Reason"),
                  Col("reference", "Reference"), Col("by", "By")], rows)


@report("product_consumption", "Inventory", "Product Consumption Report", caps=STOCK, all_caps=ALL, filters="drocb",
        desc="Products used in treatments (cabin / back-bar), totalled per product.")
def product_consumption(c):
    acc = defaultdict(lambda: {"qty": 0, "times": 0})
    cost = _last_costs()
    names = {}
    for m in _moves(c, [K.CONSUME]):
        k = (m.outlet.name if c.by_outlet else "", m.product_id)
        names[m.product_id] = (m.product.sku, m.product.name, m.product.brand)
        acc[k]["qty"] += -m.quantity
        acc[k]["times"] += 1
    rows = []
    for (o, pid), a in sorted(acc.items(), key=lambda kv: (kv[0][0], -kv[1]["qty"])):
        sku, name, brand = names[pid]
        unit = cost.get(pid)
        rows.append({"outlet": o, "sku": sku, "product": name, "brand": brand, "qty": a["qty"], "times": a["times"],
                     "cost": unit, "value": money(unit * a["qty"]) if unit is not None else None})
    cols = ([Col("outlet", "Outlet")] if c.by_outlet else []) + [
        Col("sku", "SKU"), Col("product", "Product"), Col("brand", "Brand"), Col("qty", "Used", "int", True),
        Col("times", "Times recorded", "int", True), Col("cost", "Last cost", "money", False), Col("value", "Cost of use", "money")]
    return Table(cols, rows)
