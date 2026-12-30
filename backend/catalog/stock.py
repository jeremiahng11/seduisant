"""Stock changes. Every change goes through move() so it is recorded as a StockMovement."""
from django.db import transaction

from catalog.models import Stock, StockMovement
from core import audit
from core.errors import BusinessError

K = StockMovement.Kind


@transaction.atomic
def move(product, outlet, delta, kind, by=None, *, reference="", note="", unit_cost=None, other_outlet=None, invoice=None,
         log=True):
    st, _ = Stock.objects.select_for_update().get_or_create(product=product, outlet=outlet)
    st.quantity += int(delta)
    st.save(update_fields=["quantity"])
    m = StockMovement.objects.create(product=product, outlet=outlet, kind=kind, quantity=int(delta), balance=st.quantity,
                                     reference=(reference or "")[:60], note=(note or "")[:200], unit_cost=unit_cost,
                                     other_outlet=other_outlet, invoice=invoice, by=by)
    if log:
        audit.log("stock.move", actor=by, outlet=outlet, entity="StockMovement", entity_id=m.pk,
                  after={"product": product.sku, "kind": kind, "quantity": int(delta), "balance": st.quantity,
                         "reference": reference, "other_outlet": getattr(other_outlet, "pk", None)})
    return m


@transaction.atomic
def record(product, outlet, kind, qty, by, *, to_outlet=None, count=None, reference="", note="", unit_cost=None):
    """What staff key in. qty is positive; ADJUST takes the counted figure (count) instead."""
    if kind == K.ADJUST:
        if count is None or int(count) < 0:
            raise BusinessError("bad_count", "Enter the number counted (0 or more)")
        current = Stock.objects.select_for_update().get_or_create(product=product, outlet=outlet)[0].quantity
        delta = int(count) - current
        if delta == 0:
            raise BusinessError("no_change", f"The count already shows {current}")
        if not note:
            raise BusinessError("reason_required", "Say why the count changed (e.g. damaged, stock take)")
        return [move(product, outlet, delta, K.ADJUST, by, reference=reference, note=note)]
    qty = int(qty or 0)
    if qty < 1:
        raise BusinessError("bad_quantity", "Enter a quantity of 1 or more")
    if kind == K.IN:
        return [move(product, outlet, qty, K.IN, by, reference=reference, note=note, unit_cost=unit_cost)]
    if kind in (K.OUT, K.CONSUME):
        if kind == K.OUT and not note:
            raise BusinessError("reason_required", "Say why the stock is going out (returned to supplier, expired…)")
        return [move(product, outlet, -qty, kind, by, reference=reference, note=note)]
    if kind == "TRANSFER":
        if to_outlet is None or to_outlet.pk == outlet.pk:
            raise BusinessError("bad_transfer", "Choose a different outlet to transfer to")
        out = move(product, outlet, -qty, K.TRANSFER_OUT, by, reference=reference, note=note, other_outlet=to_outlet)
        inn = move(product, to_outlet, qty, K.TRANSFER_IN, by, reference=reference, note=note, other_outlet=outlet)
        return [out, inn]
    raise BusinessError("bad_kind", "Unknown stock change")
