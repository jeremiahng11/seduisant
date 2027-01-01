"""Client app shop: buy treatments, packages and products, then pay online."""
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core import audit, conf
from core.errors import BusinessError
from core.models import Outlet
from core.permissions import IsClient
from sales import services
from sales.models import Invoice

MAX_QTY = 10


@api_view(["POST"])
@permission_classes([IsClient])
def shop_checkout(request):
    """items: [{item_type: SERVICE|PACKAGE|PRODUCT, item_id, qty}], outlet: where she'll use / collect them."""
    from catalog.models import Package, Product, Service
    from sales.payments import provider
    from sales.api import InvoiceSerializer
    client = request.user.client
    outlet = Outlet.objects.filter(pk=request.data.get("outlet"), is_active=True).first()
    if not outlet:
        raise BusinessError("outlet_required", "Choose the outlet where you'll have your treatments and collect products")
    items = request.data.get("items") or []
    if not items:
        raise BusinessError("cart_empty", "Your cart is empty")
    if len(items) > 20:
        raise BusinessError("cart_too_big", "Up to 20 different items per order")
    models = {"SERVICE": Service, "PACKAGE": Package, "PRODUCT": Product}
    lines = []
    for it in items:
        kind = str(it.get("item_type", "")).upper()
        if kind in ("SET", "PRODUCT") and not conf.get("APP_PRODUCT_PRICES"):
            raise BusinessError("shop_closed", "Products are bought at the outlet. Please ask our staff on your next visit.")
        if kind == "SET":      # a set promo shown in the app; checked in create_invoice
            try:
                qty = int(it.get("qty") or 1)
            except (TypeError, ValueError):
                qty = 0
            if not 1 <= qty <= MAX_QTY:
                raise BusinessError("bad_qty", f"Choose a quantity from 1 to {MAX_QTY}")
            lines.append({"item_type": "SET", "item_id": it.get("item_id"), "qty": qty,
                          "credits": [{"staff_id": client.consultant_id, "share": 100}] if client.consultant_id else []})
            continue
        if kind not in models:
            raise BusinessError("bad_item", "Unknown item")
        if kind != "PRODUCT" and conf.get("CLIENT_BOOK_OWNED_ONLY"):
            raise BusinessError("products_only", "Treatments and packages are arranged with the outlet")
        try:
            qty = int(it.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 0
        if not 1 <= qty <= MAX_QTY:
            raise BusinessError("bad_qty", f"Choose a quantity from 1 to {MAX_QTY}")
        obj = models[kind].objects.filter(pk=it.get("item_id"), is_active=True).first()
        ok = obj is not None and obj.outlets.filter(pk=outlet.pk).exists()
        if ok and kind == "SERVICE":
            ok = obj.bookable_in_app
        if ok and kind == "PRODUCT":
            ok = obj.sold_in_eshop and not obj.is_backbar and obj.normal_price > 0
        if not ok:
            raise BusinessError("not_available", f"{getattr(obj, 'name', 'An item')} isn't available at {outlet.name} in the app")
        # The client always pays the normal price; staff credit for commission goes to her consultant, if she has one.
        credits = [{"staff_id": client.consultant_id, "share": 100}] if client.consultant_id else []
        line = {"item_type": kind, "item_id": obj.pk, "qty": qty, "unit_price": str(obj.normal_price), "credits": credits}
        if it.get("combo_id") and kind == "PRODUCT":
            line["combo_id"] = it["combo_id"]      # checked in create_invoice: live, at this outlet, shown in the app
        lines.append(line)
    with transaction.atomic():
        inv = services.create_invoice(outlet=outlet, client=client, channel=Invoice.Channel.APP, lines=lines,
                                      by=request.user, notes="Ordered in the app")
        Invoice.objects.filter(pk=inv.pk).update(sent_at=timezone.now())
    inv.refresh_from_db()
    if inv.status != Invoice.Status.UNPAID:
        raise BusinessError("not_payable", "This order can't be paid online. Please contact the outlet.")
    audit.log("shop.order", actor=request.user, outlet=outlet.pk, entity="Invoice", entity_id=inv.pk,
              after={"code": inv.code, "total": str(inv.total), "items": len(lines)})
    if not conf.get("ONLINE_PAYMENTS"):
        # pay at the outlet: the order waits there; it is handed over once staff mark it paid
        from core.notify import notify
        from core.models import Role, User
        for u in User.objects.filter(outlet=outlet, is_active=True, role__in=[Role.OUTLET_MANAGER, Role.FRONT_DESK]):
            notify(u, "shop_order", "New app order to collect", f"{client.user.name} · {inv.code}", invoice=inv.pk)
        return Response({"invoice": InvoiceSerializer(inv, context={"request": request}).data, "paid": False,
                         "pay_at_outlet": True})
    co = provider().checkout(inv, request.data.get("method", "FPX"))
    if co.get("completed"):
        inv = services.mark_paid(inv, co.get("method", "FPX"), inv.total, co["ref"], by=request.user)
        return Response({"invoice": InvoiceSerializer(inv, context={"request": request}).data, "paid": True})
    return Response({"invoice": InvoiceSerializer(inv, context={"request": request}).data, **co})
