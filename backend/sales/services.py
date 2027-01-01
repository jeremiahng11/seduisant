import secrets
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from catalog.models import PromoItem
from core import audit, pins
from core import currency
from core.errors import BusinessError
from core.notify import notify
from people.models import PackageBalance, SessionLedger, StaffProfile
from sales import discount as disc
from sales.models import (Invoice, InvoiceLine, LineCredit, Payment, PriceOverrideRequest, Refund, RefundLine)

ITEM_FIELD = {"SERVICE": "service", "PACKAGE": "package", "PRODUCT": "product"}


def new_code(prefix):
    return f"{prefix}-{timezone.localdate():%y%m%d}-{secrets.token_hex(3).upper()}"


# =====================================================================
# Flexible pricing & minimum price control
# =====================================================================
def check_price(item_type, item, unit_price, outlet_id, promo_campaign=None):
    """Return the PriceStatus for a selling price, or raise if it can never be allowed.

    - min ≤ price ≤ max                          -> OK (staff may adjust freely)
    - price > max                                -> rejected
    - authorised, live promo covering the item   -> PROMO (price may go down to the promo price)
    - price < min otherwise                      -> NEEDS_APPROVAL (management must approve)
    """
    unit_price = Decimal(str(unit_price))
    if unit_price <= 0:
        raise BusinessError("bad_price", "Price must be above zero")
    if unit_price > item.max_price:
        raise BusinessError("above_max", f"Maximum selling price for {item.name} is {currency.fmt(item.max_price)}",
                            extra={"max_price": str(item.max_price)})
    if promo_campaign is not None:
        if not promo_campaign.is_live(outlet_id):
            raise BusinessError("promo_not_live", "This promotion is not authorised or not running at this outlet")
        promo = PromoItem.objects.filter(campaign=promo_campaign, **{ITEM_FIELD[item_type]: item}).first()
        if not promo:
            raise BusinessError("not_in_promo", f"{item.name} is not part of {promo_campaign.name}")
        if unit_price < promo.promo_price:
            raise BusinessError("below_promo", f"Promotional price is {currency.fmt(promo.promo_price)}")
        return InvoiceLine.PriceStatus.PROMO
    if unit_price >= item.min_price:
        return InvoiceLine.PriceStatus.OK
    return InvoiceLine.PriceStatus.NEEDS_APPROVAL


def _deposit_amount(spec, client):
    """A deposit line: staff type the amount (e.g. RM 100). It must be for a client, so it can go into her balance."""
    if client is None:
        raise BusinessError("deposit_needs_client", "A deposit must be for a client: choose her first")
    try:
        amt = Decimal(str(spec.get("deposit_amount") or spec.get("unit_price") or "")).quantize(disc.CENT)
    except Exception:
        raise BusinessError("bad_deposit", "Enter the deposit amount, e.g. 100")
    if amt <= 0 or amt > Decimal("100000"):
        raise BusinessError("bad_deposit", "Enter a deposit amount above zero")
    return amt


def listed_price(item):
    """The price discounts come off (and the 'Listed price' staff see): a product's normal price; a treatment's or
    package's maximum price."""
    if item.__class__.__name__ == "Product" and item.normal_price and item.normal_price > 0:
        return item.normal_price
    return item.max_price


def is_foc(item):
    """A free-of-charge item (SKU ending -F or 'FOC' in the name) priced at RM 0: it goes on an invoice at RM 0."""
    sku, name = (getattr(item, "sku", "") or "").upper(), (getattr(item, "name", "") or "").upper()
    return (sku.endswith("-F") or "FOC" in name) and listed_price(item) <= 0


def _markup_price(item, spec):
    """Selling above the listed price (a mark-up): only ever higher than the price, never lower."""
    try:
        price = Decimal(str(spec["markup_price"])).quantize(disc.CENT)
    except Exception:
        raise BusinessError("bad_markup", "Enter the marked-up price as a number, e.g. 388")
    lp = listed_price(item)
    if lp <= 0:
        raise BusinessError("no_price", f"{item.name} has no price yet. Ask HQ to set its price.")
    if price < lp:
        raise BusinessError("markup_below_price", f"A mark-up can only raise the price: {item.name} is "
                            f"{currency.fmt(lp)}, so enter that or more. To lower it, give a discount.",
                            extra={"price": str(lp)})
    return price


def _discounted_price(kind, item, spec, by, list_price=None):
    """Price for a staff invoice line: the maximum price (or the marked-up price) less a discount no bigger than the
    allowed limit."""
    list_price = list_price or listed_price(item)
    if list_price <= 0:
        raise BusinessError("no_price", f"{item.name} has no price yet. Ask HQ to set its maximum price.")
    raw = spec.get("discount_percent")
    amt_raw = spec.get("discount_amount")
    voucher = None
    if spec.get("voucher_id"):
        from catalog.models import DiscountVoucher
        voucher = DiscountVoucher.objects.filter(pk=spec["voucher_id"]).first()
        if voucher is None or not voucher.is_live():
            raise BusinessError("voucher_not_live", "That voucher isn't available")
        if voucher.scope != "ANY" and voucher.scope != kind:
            raise BusinessError("voucher_scope", f"{voucher.name} is for {voucher.get_scope_display().lower()} only")
        if int(spec.get("qty", 1)) != 1:
            raise BusinessError("voucher_qty", "A voucher is for one item: put other units on a separate line")
        if not voucher.up_to or amt_raw in (None, ""):
            amt_raw = voucher.amount
            cap_amt = (list_price * disc.cap_for(kind, item) / Decimal("100")).quantize(disc.CENT, rounding="ROUND_DOWN")
            if Decimal(str(amt_raw)) > cap_amt and not disc.can_exceed_cap(by):
                amt_raw = cap_amt               # a fixed voucher never takes more than the discount limit
        elif Decimal(str(amt_raw)) > voucher.amount:
            raise BusinessError("voucher_too_much", f"{voucher.name} is up to {currency.fmt(voucher.amount)}")
    try:
        if amt_raw not in (None, ""):          # discount in ringgit off each unit
            amt = Decimal(str(amt_raw)).quantize(disc.CENT)
            if amt < 0 or amt >= list_price:
                raise BusinessError("bad_discount", f"The discount must be less than {currency.fmt(list_price)}")
            price = list_price - amt
            pct = disc.pct_off(list_price, price)
        elif raw not in (None, ""):
            pct = Decimal(str(raw)).quantize(disc.CENT)
            price = disc.price_after(list_price, pct)
        else:
            price = Decimal(str(spec.get("unit_price") or list_price)).quantize(disc.CENT)
            pct = disc.pct_off(list_price, price)
    except BusinessError:
        raise
    except Exception:
        raise BusinessError("bad_discount", "Enter the discount as a number, e.g. 10 for 10%")
    if price > list_price:
        raise BusinessError("above_max", f"The price of {item.name} is {currency.fmt(list_price)}",
                            extra={"max_price": str(list_price)})
    if pct < 0 or price <= 0:
        raise BusinessError("bad_discount", "The discount must be from 0% to below 100%")
    cap = disc.cap_for(kind, item)
    if pct > cap and not disc.can_exceed_cap(by):
        raise BusinessError("over_max_discount",
                            (f"The most you can give on {item.name} is {disc.fmt(cap)}% off "
                             f"({currency.fmt(disc.price_after(list_price, cap))})") if cap > 0 else
                            f"No discount is allowed on {item.name}. It sells at {currency.fmt(list_price)}.",
                            extra={"max_discount": str(cap), "lowest_price": str(disc.price_after(list_price, cap))})
    return price, pct, voucher


@transaction.atomic
def set_credits(inv, data, by):
    """Change the staff sharing on an invoice after it was made. Not once the commission for a month it was paid in
    has been approved with payroll (that would change a published payslip)."""
    from compensation.models import CommissionStatement
    if not by.has_cap("bookings.all") and inv.outlet_id != by.outlet_id:
        raise BusinessError("forbidden", "Not an invoice of your outlet", 403)
    if inv.status == Invoice.Status.VOID:
        raise BusinessError("cancelled", "This invoice was cancelled")
    months = {(timezone.localtime(p.at).year, timezone.localtime(p.at).month) for p in inv.payments.exclude(method="PACKAGE")}
    for y, m in months:
        if CommissionStatement.objects.filter(year=y, month=m, status=CommissionStatement.Status.APPROVED).exists():
            raise BusinessError("payroll_locked", f"Commission for {m:02d}/{y} is already approved with payroll. "
                                                  "Ask the Owner to correct it in next month's payroll.")
    lines = {l.pk: l for l in inv.lines.exclude(item_type=InvoiceLine.ItemType.CUSTOM).prefetch_related("credits__staff__user")}
    plan = {}
    if data.get("all") is not None:
        plan = {pk: data["all"] for pk in lines}
    for it in data.get("lines") or []:
        pk = int(it.get("line") or 0)
        if pk not in lines:
            raise BusinessError("bad_line", "That item isn't on this invoice")
        plan[pk] = it.get("credits") or []
    if not plan:
        raise BusinessError("nothing_to_change", "Choose the staff sharing")
    before, after = {}, {}
    for pk, credits in plan.items():
        line = lines[pk]
        for c in credits:
            if not StaffProfile.objects.filter(pk=c.get("staff_id"), user__is_active=True).exists():
                raise BusinessError("staff_required", "Choose an active staff member")
        if len({c["staff_id"] for c in credits}) != len(credits):
            raise BusinessError("bad_split", "The same staff member is listed twice")
        before[str(pk)] = [(c.staff.user.name, str(c.share)) for c in line.credits.all()]
        line.credits.all().delete()
        _credit(line, credits)
        after[str(pk)] = [(c.staff.user.name, str(c.share)) for c in line.credits.select_related("staff__user")]
    audit.log("invoice.credits_changed", actor=by, outlet=inv.outlet_id, entity="Invoice", entity_id=inv.pk,
              before={"code": inv.code, "credits": before}, after={"credits": after})
    return inv


def _credit(line, credits):
    if len(credits) > 3:
        raise BusinessError("too_many_credits", "Split a sale across at most 3 staff")
    if credits and sum(Decimal(str(c["share"])) for c in credits) != 100:
        raise BusinessError("bad_split", "Commission split must add up to 100%")
    for c in credits:
        LineCredit.objects.create(line=line, staff_id=c["staff_id"], share=Decimal(str(c["share"])))


def _set_lines(inv, spec, outlet, channel, group):
    """A set promo becomes one line per product (so stock, collection, reports and commission work per product),
    the set price shared over them by their normal value. The lines add up to the set price exactly."""
    from catalog.models import ProductSet
    st = ProductSet.objects.prefetch_related("items__product", "outlets").filter(pk=spec.get("item_id")).first()
    if st is None or not st.is_live(outlet.pk):
        raise BusinessError("set_not_live", f"That combo isn't available at {outlet.name}")
    if channel == Invoice.Channel.APP and not st.show_in_app:
        raise BusinessError("set_not_live", f"{st.name} isn't available in the app")
    n = int(spec.get("qty", 1))
    if n < 1:
        raise BusinessError("bad_qty", "Quantity must be at least 1")
    comps = list(st.items.all())
    if not comps:
        raise BusinessError("set_empty", f"{st.name} has no products")
    for c in comps:
        if not c.product.outlets.filter(pk=outlet.pk).exists():
            raise BusinessError("not_at_outlet", f"{c.product.name} (in {st.name}) is not sold at {outlet.name}")
    worth = sum((listed_price(c.product) * c.qty for c in comps), Decimal("0")) or Decimal(len(comps))
    target = st.price * n
    plan, allocated = [], Decimal("0")
    for c in comps:
        units = c.qty * n
        weight = (listed_price(c.product) * c.qty) if worth else Decimal("1")
        unit = (st.price * weight / worth / c.qty).quantize(Decimal("0.01"))
        plan.append([c.product, units, unit])
        allocated += unit * units
    diff = target - allocated               # rounding cents: carried by one unit of the first product
    if diff:
        p, units, unit = plan[0]
        if units == 1:
            plan[0][2] = unit + diff
        else:
            plan[0][1] = units - 1
            plan.insert(1, [p, 1, unit + diff])
    out = []
    for p, units, unit in plan:
        out.append(InvoiceLine.objects.create(
            invoice=inv, item_type=InvoiceLine.ItemType.PRODUCT, product=p, qty=units, unit_price=unit,
            min_price=p.min_price, max_price=p.max_price, list_price=listed_price(p),
            discount_percent=max(disc.pct_off(listed_price(p), unit), Decimal("0")), product_set=st, set_group=group,
            description=f"{st.name} (combo)"[:200], price_status=InvoiceLine.PriceStatus.OK))
    return out


@transaction.atomic
def create_invoice(*, outlet, client, channel, lines, by, appointment=None, due_date=None, notes="", staff_pricing=False):
    """lines: [{item_type, item_id, qty, unit_price | discount_percent, promo_campaign_id?, credits:[{staff_id, share}], reason?}]
    staff_pricing: an invoice keyed in by staff — under the DISCOUNT rule the list price is the item's maximum price
    and the discount is capped (company limit per kind, or the item's own limit); management may go beyond it.
    item_type CUSTOM: {description, unit_price, qty} — management only, no commission, no price range."""
    from catalog.models import Package, Product, PromoCampaign, Service
    models = {"SERVICE": Service, "PACKAGE": Package, "PRODUCT": Product}
    if client is None and any(spec.get("item_type") == "PACKAGE" for spec in lines):
        raise BusinessError("client_required", "Choose the client who is buying the package")
    if not lines:
        raise BusinessError("no_lines", "Add at least one item")
    inv = Invoice.objects.create(code=new_code("INV"), currency=currency.code(), outlet=outlet, client=client, channel=channel, created_by=by,
                                 appointment=appointment, due_date=due_date, notes=(notes or "")[:500])
    total = Decimal("0")
    needs_approval = False
    set_no = 0
    for spec in lines:
        it = spec["item_type"]
        if it == "SET":
            set_no += 1
            for line in _set_lines(inv, spec, outlet, channel, set_no):
                _credit(line, spec.get("credits") or [])
                total += line.amount
            continue
        if it == "CUSTOM":
            if by is None or not by.has_cap("pricing.approve"):
                raise BusinessError("forbidden", "Only management can add other charges to an invoice", 403)
            desc = (spec.get("description") or "").strip()
            price = Decimal(str(spec.get("unit_price") or "0"))
            if not desc or price <= 0:
                raise BusinessError("bad_line", "An other charge needs a description and an amount above zero")
            line = InvoiceLine.objects.create(invoice=inv, item_type=it, qty=int(spec.get("qty", 1)), unit_price=price,
                                              min_price=price, max_price=price, description=desc[:200])
            total += line.amount
            continue
        item = models[it].objects.get(pk=spec["item_id"])
        if not getattr(item, "is_deposit", False) and not item.outlets.filter(pk=outlet.pk).exists():
            raise BusinessError("not_at_outlet", f"{item.name} is not sold at {outlet.name}")
        promo = PromoCampaign.objects.filter(pk=spec.get("promo_campaign_id")).first() if spec.get("promo_campaign_id") else None
        combo = voucher = marked = None
        if spec.get("combo_id"):
            from catalog.models import ProductCombo
            combo = ProductCombo.objects.filter(pk=spec["combo_id"], product_id=item.pk if it == "PRODUCT" else None).first()
            if combo is None or not combo.is_live(outlet.pk):
                raise BusinessError("combo_not_live", f"That combo for {item.name} isn't available at {outlet.name}")
            if channel == Invoice.Channel.APP and not combo.show_in_app:
                raise BusinessError("combo_not_live", f"That combo for {item.name} isn't available in the app")
            promo = None
        if combo is not None:
            price, status, pct = combo.price, InvoiceLine.PriceStatus.OK, Decimal("0")
        elif is_foc(item):
            price, status, pct = Decimal("0"), InvoiceLine.PriceStatus.OK, Decimal("0")    # free of charge
        elif it == "SERVICE" and getattr(item, "is_deposit", False):
            price, status, pct = _deposit_amount(spec, client), InvoiceLine.PriceStatus.OK, Decimal("0")
            spec = {**spec, "qty": 1}
        elif staff_pricing and promo is None and spec.get("markup_price") not in (None, ""):
            marked = _markup_price(item, spec)     # the discount, if any, is taken off the marked-up price
            if disc.rule() == "DISCOUNT":
                price, pct, voucher = _discounted_price(it, item, spec, by, list_price=marked)
            else:
                price, pct = marked, Decimal("0")
            status = InvoiceLine.PriceStatus.OK
        elif staff_pricing and disc.rule() == "DISCOUNT" and promo is None:
            price, pct, voucher = _discounted_price(it, item, spec, by)
            status = InvoiceLine.PriceStatus.OK
        else:
            price = Decimal(str(spec.get("unit_price", item.normal_price)))
            status = check_price(it, item, price, outlet.pk, promo)
            pct = max(disc.pct_off(item.max_price, price), Decimal("0"))
        marked_from = listed_price(item) if marked is not None else None
        listed = marked if marked is not None else listed_price(item)
        trial_line, trial_amt = None, Decimal("0")
        if spec.get("trial_credit_line_id") and combo is None:
            from sales import trial_credit
            price, trial_amt, trial_line = trial_credit.apply(spec, client, it, price, int(spec.get("qty", 1)))
        line = InvoiceLine.objects.create(invoice=inv, item_type=it, qty=int(spec.get("qty", 1)), unit_price=price,
                                          trial_credit_from=trial_line, trial_credit=trial_amt,
                                          min_price=item.min_price, max_price=item.max_price, promo_campaign=promo,
                                          list_price=listed_price(item) * combo.units if combo else listed,
                                          marked_up_from=marked_from,
                                          discount_percent=pct, combo=combo, voucher=voucher,
                                          discount_amount=(listed - price) if voucher or spec.get("discount_amount") not in (None, "") else Decimal("0"),
                                          description=(f"{combo.title} · {combo.units} units" if combo else ""),
                                          price_status=status, **{ITEM_FIELD[it]: item})
        _credit(line, spec.get("credits") or [])
        if status == InvoiceLine.PriceStatus.NEEDS_APPROVAL:
            needs_approval = True
            PriceOverrideRequest.objects.create(line=line, requested_by=by, requested_price=price,
                                                reason=(spec.get("reason") or "")[:200])
        total += line.amount
    inv.total = total
    inv.status = Invoice.Status.NEEDS_APPROVAL if needs_approval else Invoice.Status.UNPAID
    inv.save(update_fields=["total", "status"])
    audit.log("invoice.create", actor=by, outlet=outlet, entity="Invoice", entity_id=inv.pk,
              after={"code": inv.code, "client": getattr(client, "code", None), "total": total, "status": inv.status,
                     "due_date": due_date, "lines": [{"type": l.item_type, "item": l.item.name, "qty": l.qty,
                                                      "price": l.unit_price, "listed": l.list_price, "marked_up_from": l.marked_up_from,
                                                      "trial_credit": l.trial_credit, "trial_from": l.trial_credit_from_id, "combo": l.combo_id, "set": l.product_set_id,
                                                      "voucher": l.voucher_id} for l in inv.lines.all()]})
    if needs_approval:
        from core.models import Role, User
        for u in User.objects.filter(role__in=[Role.OWNER, Role.HQ_ADMIN], is_active=True):
            notify(u, "price_approval", "Price below minimum needs approval", f"{inv.code} at {outlet.name}",
                   invoice=inv.pk)
    if total == 0 and not needs_approval:
        inv = settle_free(inv, by)          # only free-of-charge items: nothing to pay
    return inv


@transaction.atomic
def decide_price_override(req, by, approve):
    by.require("pricing.approve")
    if req.status != PriceOverrideRequest.Status.PENDING:
        raise BusinessError("not_pending", "Already decided")
    req.status = PriceOverrideRequest.Status.APPROVED if approve else PriceOverrideRequest.Status.DECLINED
    req.decided_by, req.decided_at = by, timezone.now()
    req.save()
    line = req.line
    inv = line.invoice
    if approve:
        line.price_status = InvoiceLine.PriceStatus.APPROVED
        line.save(update_fields=["price_status"])
    else:
        # Declined: line returns to the minimum price.
        line.unit_price, line.price_status = line.min_price, InvoiceLine.PriceStatus.OK
        line.save(update_fields=["unit_price", "price_status"])
        inv.total = sum((l.amount for l in inv.lines.all()), Decimal("0"))
    if not PriceOverrideRequest.objects.filter(line__invoice=inv, status=PriceOverrideRequest.Status.PENDING).exists():
        inv.status = Invoice.Status.UNPAID
    inv.save()
    audit.log("price_override." + ("approve" if approve else "decline"), actor=by, outlet=inv.outlet_id,
              entity="InvoiceLine", entity_id=line.pk, after={"price": req.requested_price})
    notify(req.requested_by, "price_approval", "Price " + ("approved" if approve else "declined"), inv.code)
    return req


def instalments_allowed(inv):
    """Any invoice for a client (treatments, products, packages or a mix) can be paid in instalments. A walk-in
    without a client pays in full: there'd be nobody to collect the balance from."""
    return bool(inv.client_id) and inv.lines.exists()


OUTLET_SESSIONS = "Bought at the outlet"


def issue_service_sessions(inv, by, booked=None):
    """A treatment bought more than once (e.g. 5 × Eye Treatment), or once on a sale not made for a booking, goes
    into the client's balance, like a package:
    each visit books one (or more) sessions, and a session is only used up when the treatment is done and
    confirmed. Until the invoice is paid, only the sessions booked with it can be used; the rest unlock on payment.
    booked: {service_id: sessions booked with this invoice}. Returns {line_id: balance}."""
    if inv.client_id is None or inv.channel == "APP" or inv.status == Invoice.Status.VOID:
        return {}
    paid = inv.status == Invoice.Status.PAID
    # A treatment bought once on a sale with no booking also goes into her balance, so it can be booked later.
    # With a booking (now or attached later) it is booked as it is — unless a balance was already made for it.
    single = booked is None and not Invoice.objects.filter(pk=inv.pk, appointment__isnull=False).exists()
    booked = dict(booked or {})
    out = {}
    for line in inv.lines.filter(item_type=InvoiceLine.ItemType.SERVICE, qty__gte=1).select_related("service").order_by("pk"):
        if line.service.is_deposit:
            continue
        bal = PackageBalance.objects.select_for_update().filter(invoice_line=line, note=OUTLET_SESSIONS).first()
        if line.qty == 1 and bal is None and not single:
            continue
        if bal is None:
            n = min(int(booked.pop(line.service_id, 0) or 0), line.qty)
            usable = line.qty if paid else n
            bal = PackageBalance.objects.create(
                client=inv.client, service=line.service, sessions_total=line.qty, sessions_left=usable,
                sessions_locked=line.qty - usable, invoice_line=line, reference=inv.code, note=OUTLET_SESSIONS,
                client_owing=Decimal("0") if paid else line.amount)
            if usable:
                SessionLedger.objects.create(balance=bal, delta=usable, kind=SessionLedger.Kind.PURCHASE, by=by)
        elif paid and (bal.sessions_locked or bal.client_owing):
            unlock = bal.sessions_locked
            bal.sessions_left += unlock
            bal.sessions_locked, bal.client_owing = 0, Decimal("0")
            bal.save(update_fields=["sessions_left", "sessions_locked", "client_owing"])
            if unlock:
                SessionLedger.objects.create(balance=bal, delta=unlock, kind=SessionLedger.Kind.PURCHASE, by=by)
        elif not paid and inv.paid_amount > 0 and inv.total > 0 and bal.sessions_locked:
            # paid in instalments: sessions unlock in proportion to what she has paid so far
            import math
            frac = inv.paid_amount / inv.total
            target = int(math.floor(bal.sessions_total * frac + Decimal("0.000001")))
            unlock = max(min(target - (bal.sessions_total - bal.sessions_locked), bal.sessions_locked), 0)
            bal.sessions_left += unlock
            bal.sessions_locked -= unlock
            bal.client_owing = (line.amount * (1 - frac)).quantize(Decimal("0.01"))
            bal.save(update_fields=["sessions_left", "sessions_locked", "client_owing"])
            if unlock:
                SessionLedger.objects.create(balance=bal, delta=unlock, kind=SessionLedger.Kind.PURCHASE, by=by)
        out[line.pk] = bal
    return out


def void_service_sessions(inv, by):
    """A cancelled (unpaid) invoice: its unused treatment sessions go too."""
    for bal in PackageBalance.objects.select_for_update().filter(invoice_line__invoice=inv, note=OUTLET_SESSIONS):
        gone = bal.sessions_left + bal.sessions_locked
        if gone:
            bal.sessions_left = bal.sessions_locked = 0
            bal.client_owing = Decimal("0")
            bal.save(update_fields=["sessions_left", "sessions_locked", "client_owing"])
            SessionLedger.objects.create(balance=bal, delta=-gone, kind=SessionLedger.Kind.ADJUST, by=by)


def _issue_packages(inv, by):
    """Package sessions for what has been paid so far. Paying in instalments unlocks sessions as the client pays;
    the free treatments and gifts that come with a package are given once it is fully paid."""
    import math
    paid_all = inv.paid_amount >= inv.total
    frac = (inv.paid_amount / inv.total) if inv.total else Decimal("1")
    for line in inv.lines.filter(item_type=InvoiceLine.ItemType.PACKAGE).select_related("package__service"):
        pkg = line.package
        mains = list(PackageBalance.objects.select_for_update().filter(invoice_line=line, package=pkg, service=pkg.service,
                                                                       note=""))
        usable = pkg.sessions if paid_all else int(math.floor(pkg.sessions * frac + Decimal("0.000001")))
        owing_each = (line.unit_price * (1 - frac)).quantize(Decimal("0.01")) if not paid_all else Decimal("0")
        while len(mains) < line.qty:
            bal = PackageBalance.objects.create(
                client=inv.client, package=pkg, service=pkg.service, sessions_total=pkg.sessions, sessions_left=0,
                sessions_locked=pkg.sessions, invoice_line=line, reference=inv.code,
                expires=(timezone.localdate() + timedelta(days=pkg.validity_days)) if pkg.validity_days else None)
            mains.append(bal)
        for bal in mains:
            issued = bal.sessions_total - bal.sessions_locked
            unlock = max(min(usable - issued, bal.sessions_locked), 0)
            if unlock:
                bal.sessions_locked -= unlock
                bal.sessions_left += unlock
                SessionLedger.objects.create(balance=bal, delta=unlock, kind=SessionLedger.Kind.PURCHASE, by=by)
            bal.client_owing = owing_each
            bal.save(update_fields=["sessions_locked", "sessions_left", "client_owing"])
        if paid_all and not PackageBalance.objects.filter(invoice_line=line).exclude(note="").exists():
            exp = mains[0].expires if mains else None
            for _ in range(line.qty):
                for extra in pkg.extras.select_related("service", "product"):   # free treatments and gifts
                    if extra.service_id:
                        eb = PackageBalance.objects.create(
                            client=inv.client, package=pkg, service=extra.service, sessions_total=extra.quantity,
                            sessions_left=extra.quantity, note=f"Comes with {pkg.name}"[:120], reference=inv.code,
                            expires=exp, invoice_line=line)
                        SessionLedger.objects.create(balance=eb, delta=extra.quantity, kind=SessionLedger.Kind.PURCHASE,
                                                     by=by)
                    elif extra.product_id:
                        from sales.models import ProductOwed
                        ProductOwed.objects.create(client=inv.client, product=extra.product, outlet=inv.outlet,
                                                   quantity=extra.quantity, value=extra.value * extra.quantity,
                                                   reference=inv.code, sold_at=timezone.now(), invoice=inv)
        if inv.appointment_id:      # a booking made with this invoice takes its session from the new package
            from bookings.models import AppointmentItem
            first = next((b for b in mains if b.sessions_left > 0), None)
            if first:
                AppointmentItem.objects.filter(appointment_id=inv.appointment_id, service=pkg.service,
                                               package_balance__isnull=True, price=0).update(package_balance=first)


@transaction.atomic
def record_payment(inv, method, amount, provider_ref="", by=None, items=None, rounding=None, paid_on=None, pin=None):
    """Money received for an invoice (at the outlet terminal, cash, DuitNow…). The full balance marks it paid;
    a smaller amount is an instalment, which only package-only invoices allow. `items` pays it with several
    payment types at once (e.g. part cash, part card): [{payment_type, amount, card_type, bank, ref, ...}]."""
    from sales import payment_types
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if inv.status == Invoice.Status.NEEDS_APPROVAL:
        raise BusinessError("needs_approval", "A price on this invoice is waiting for management approval")
    if inv.status == Invoice.Status.PAID:
        return inv
    if inv.status == Invoice.Status.VOID:
        raise BusinessError("cancelled", "This invoice was cancelled")
    if paid_on is not None:
        # money received on an earlier day (a back-dated sale): not before the invoice's date
        if timezone.localtime(paid_on).date() >= timezone.localdate():
            paid_on = None
        else:
            if timezone.localtime(paid_on).date() < timezone.localtime(inv.created_at).date():
                raise BusinessError("bad_date", f"The payment date can't be before the invoice date "
                                                f"({timezone.localtime(inv.created_at):%d %b %Y})")
            pins.authorise_backdate(by, inv.outlet_id, pin, "payment", paid_on, "Invoice", inv.pk)
    parsed = [payment_types.fields(it) for it in (items or [{"method": method, "amount": amount, "ref": provider_ref}])]
    if not parsed:
        raise BusinessError("bad_amount", "Enter the amount received")
    amount = sum((a for a, _ in parsed), Decimal("0"))
    if rounding not in (None, "", 0, "0"):
        try:
            r = Decimal(str(rounding)).quantize(Decimal("0.01"))
        except Exception:
            raise BusinessError("bad_rounding", "Rounding must be a few sen, e.g. -0.02")
        if r and inv.rounding:
            raise BusinessError("bad_rounding", "This invoice was already rounded")
        if abs(r) > Decimal("0.50"):
            raise BusinessError("bad_rounding", "Rounding is for the cents only (up to RM 0.50)")
        if r:
            inv.total += r
            inv.rounding = r
            inv.save(update_fields=["total", "rounding"])
    remaining = inv.total - inv.paid_amount
    if amount > remaining:
        raise BusinessError("amount_mismatch", f"The balance to pay is {currency.fmt(remaining)}")
    if amount < remaining and not instalments_allowed(inv):
        raise BusinessError("amount_mismatch", f"Pay the full {currency.fmt(remaining)}. Choose the client on the invoice "
                                               "to pay in instalments.")
    wallet = sum((a for a, f in parsed if f.get("method") == Payment.Method.WALLET), Decimal("0"))
    if wallet:
        _pay_from_wallet(inv, wallet, by)
    dep = sum((a for a, f in parsed if f.get("method") == Payment.Method.DEPOSIT), Decimal("0"))
    if dep:
        from sales import deposits
        deposits.use(inv, dep, by)
    made = [Payment.objects.create(invoice=inv, amount=a, **f) for a, f in parsed]
    if paid_on is not None:
        Payment.objects.filter(pk__in=[p.pk for p in made]).update(at=paid_on)
        audit.log("payment.backdate", actor=by, outlet=inv.outlet_id, entity="Invoice", entity_id=inv.pk,
                  after={"code": inv.code, "paid_on": paid_on, "amount": amount},
                  pin_used=by is not None and by.role not in ("OWNER", "HQ_ADMIN"))
    method = made[0].method if len(made) == 1 else "MIXED"
    provider_ref = ", ".join(payment_types.describe(p) for p in made)[:300]
    inv.paid_amount += amount
    inv.payment_method = (made[0].method if len(made) == 1 else "MIXED")[:20]
    if inv.paid_amount < inv.total:
        inv.save(update_fields=["paid_amount", "payment_method"])
        _issue_packages(inv, by)
        issue_service_sessions(inv, by)        # 5 × a treatment: sessions unlock as she pays
        audit.log("invoice.instalment", actor=by, outlet=inv.outlet_id, entity="Invoice", entity_id=inv.pk,
                  after={"code": inv.code, "method": method, "amount": amount, "paid_so_far": inv.paid_amount,
                         "balance": inv.total - inv.paid_amount, "ref": provider_ref})
        if inv.client_id:
            notify(inv.client.user, "invoice", "Instalment received",
                   f"{currency.fmt(amount)} for {inv.code}. Balance {currency.fmt(inv.total - inv.paid_amount)}.",
                   invoice=inv.pk)
        return inv
    _finish_paid(inv, by)
    if paid_on is not None:
        Invoice.objects.filter(pk=inv.pk).update(paid_at=paid_on)
        inv.paid_at = paid_on
    audit.log("invoice.paid", actor=by, outlet=inv.outlet_id, entity="Invoice", entity_id=inv.pk,
              after={"code": inv.code, "method": method, "amount": amount, "ref": provider_ref})
    return inv


def settle_free(inv, by):
    """An invoice of only free-of-charge items (RM 0): nothing to pay, so it is complete straight away — treatments
    and packages are issued and products leave stock, as on any paid invoice."""
    from django.db import transaction
    with transaction.atomic():
        return _settle_free(inv, by)


def _settle_free(inv, by):
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if inv.status != Invoice.Status.UNPAID or inv.total != 0:
        return inv
    inv.payment_method = "FOC"
    _finish_paid(inv, by)
    audit.log("invoice.paid", actor=by, outlet=inv.outlet_id, entity="Invoice", entity_id=inv.pk,
              after={"code": inv.code, "method": "FOC", "amount": Decimal("0"), "ref": "free of charge, nothing to pay"})
    return inv


def _finish_paid(inv, by):
    inv.status, inv.paid_at = Invoice.Status.PAID, timezone.now()
    inv.save(update_fields=["status", "paid_at", "paid_amount", "payment_method"])
    if inv.appointment_id:
        # The booking this bill is for is paid too (no "Unpaid" left on the calendar, no second bill).
        from bookings.models import Appointment
        Appointment.objects.filter(pk=inv.appointment_id, paid_at__isnull=True).update(paid_at=inv.paid_at)
        Appointment.objects.filter(pk=inv.appointment_id, status=Appointment.Status.AWAITING_PAYMENT) \
            .update(status=Appointment.Status.CONFIRMED)
    _issue_packages(inv, by)
    issue_service_sessions(inv, by)
    from sales import deposits
    deposits.credit_paid(inv, by)
    if inv.channel == "APP" and inv.appointment_id is None and inv.client_id:
        _fulfil_app_shop(inv, by)
    else:
        # sold over the counter: the client takes the products home now, so they leave the outlet's stock
        from catalog import stock
        for line in inv.lines.filter(item_type=InvoiceLine.ItemType.PRODUCT).select_related("product", "combo"):
            stock.move(line.product, inv.outlet, -line.units, stock.K.SALE, by, reference=inv.code, invoice=inv,
                       log=False)
    return inv


def _pay_from_wallet(inv, amount, by):
    """Take part or all of the bill from the client's wallet balance (credit vouchers, cash wallet, refunds)."""
    from people.models import Client
    if not inv.client_id:
        raise BusinessError("wallet_no_client", "A walk-in has no wallet. Choose the client on the invoice first.")
    c = Client.objects.select_for_update().get(pk=inv.client_id)
    if amount > c.wallet_balance:
        raise BusinessError("wallet_short", f"Her wallet has {currency.fmt(c.wallet_balance)}. Pay the rest another way.",
                            extra={"wallet_balance": str(c.wallet_balance)})
    before = c.wallet_balance
    c.wallet_balance -= amount
    c.save(update_fields=["wallet_balance"])
    audit.log("wallet.pay", actor=by, outlet=inv.outlet_id, entity="Client", entity_id=c.pk,
              before={"wallet": before}, after={"wallet": c.wallet_balance, "paid": amount, "invoice": inv.code})


def mark_paid(inv, method, amount, provider_ref="", by=None):
    """Pay what is left on the invoice in one go."""
    return record_payment(inv, method, amount, provider_ref, by)


def _fulfil_app_shop(inv, by):
    """Bought in the app shop: a treatment becomes a session she can book with; a product waits at her outlet."""
    from sales.models import ProductOwed
    for line in inv.lines.filter(item_type__in=[InvoiceLine.ItemType.SERVICE, InvoiceLine.ItemType.PRODUCT]) \
            .select_related("service", "product"):
        if line.item_type == InvoiceLine.ItemType.SERVICE:
            bal = PackageBalance.objects.create(client=inv.client, service=line.service, sessions_total=line.qty,
                                                sessions_left=line.qty, reference=inv.code, note="Bought in the app")
            SessionLedger.objects.create(balance=bal, delta=line.qty, kind=SessionLedger.Kind.PURCHASE, by=by)
        else:
            ProductOwed.objects.create(client=inv.client, product=line.product, outlet=inv.outlet, quantity=line.units,
                                       value=line.amount, reference=inv.code, sold_at=timezone.now(), invoice=inv,
                                       source="app")


# =====================================================================
# Refunds: full or partial, only by HQ (direct) or with today's outlet PIN
# =====================================================================
def full_refund_lines(inv, back_in_stock=True):
    """Everything not refunded yet: unused package sessions are taken back, products back in stock if asked.
    Never more than the money actually received (a rounded-down invoice pays a few sen less than its lines)."""
    from people.models import PackageBalance
    left = inv.paid_amount - inv.refunded
    out = []
    for l in inv.lines.all().order_by("-pk"):
        amt = min(l.amount - l.refunded, left)
        if amt <= 0:
            continue
        spec = {"line_id": l.pk, "amount": amt}
        if l.item_type in (InvoiceLine.ItemType.PACKAGE, InvoiceLine.ItemType.SERVICE):
            spec["return_sessions"] = sum(b.sessions_left + b.sessions_locked
                                          for b in PackageBalance.objects.filter(invoice_line=l))
        elif l.item_type == InvoiceLine.ItemType.PRODUCT and back_in_stock and str(back_in_stock).lower() not in ("0", "false"):
            spec["return_units"] = l.units - sum(r.return_units for r in l.refund_lines.all())
        out.append(spec)
        left -= amt
    return out


def _take_back_sessions(line, n, by):
    """A refunded package: the sessions she no longer has (locked ones first, then usable ones)."""
    from people.models import PackageBalance
    bals = list(PackageBalance.objects.select_for_update().filter(invoice_line=line).order_by("pk"))
    if n > sum(b.sessions_left + b.sessions_locked for b in bals):
        raise BusinessError("bad_sessions", f"{line.item.name}: only "
                            f"{sum(b.sessions_left + b.sessions_locked for b in bals)} unused sessions to take back")
    for b in bals:
        if not n:
            break
        lock = min(b.sessions_locked, n)
        b.sessions_locked -= lock
        n -= lock
        use = min(b.sessions_left, n)
        b.sessions_left -= use
        n -= use
        if lock or use:
            b.save(update_fields=["sessions_locked", "sessions_left"])
            SessionLedger.objects.create(balance=b, delta=-(lock + use), kind=SessionLedger.Kind.ADJUST, by=by)


def _return_units(inv, line, n, by):
    """Products refunded: not yet collected → no longer owed; taken home → back on the outlet's shelf."""
    from catalog import stock
    from sales.models import ProductOwed
    done = sum(r.return_units for r in line.refund_lines.all())
    if n > line.units - done:
        raise BusinessError("bad_units", f"{line.item.name}: only {line.units - done} to return")
    for o in ProductOwed.objects.select_for_update().filter(invoice=inv, product=line.product,
                                                             status=ProductOwed.Status.ACTIVE, quantity__gt=0):
        take = min(o.quantity, n)
        o.quantity -= take
        n -= take
        if not o.quantity:
            o.status = ProductOwed.Status.CANCELLED
        o.save(update_fields=["quantity", "status"])
        if not n:
            return
    if n:
        stock.move(line.product, inv.outlet, n, stock.K.RETURN, by, reference=inv.code, note="Refund", invoice=inv)


@transaction.atomic
def refund(inv, by, *, lines, method, reason, pin=None):
    """lines: [{line_id, amount, return_sessions, return_units}]. Commission reverses automatically (statements
    use net). Package sessions refunded are taken off her balance; products can go back into stock."""
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if inv.status == Invoice.Status.VOID or inv.paid_amount <= 0:
        raise BusinessError("not_paid", "Only paid invoices can be refunded")
    if not (by.has_cap("refund.direct") or by.has_cap("refund.with_pin")):
        raise BusinessError("forbidden", "You are not allowed to refund", 403)
    if not reason.strip():
        raise BusinessError("reason_required", "A reason is required")
    if not by.has_cap("bookings.all") and by.outlet_id != inv.outlet_id:
        raise BusinessError("forbidden", "Refunds can only be made at the invoice's outlet", 403)
    if not lines:
        raise BusinessError("bad_amount", "Enter what to refund")
    how = pins.authorise(by, inv.outlet_id, pin, "refund.direct", "refund", "Invoice", inv.pk)
    total = Decimal("0")
    rf = Refund.objects.create(invoice=inv, amount=0, method=method, reason=reason[:200], authorised_by=by,
                               authorisation=how)
    for spec in lines:
        line = InvoiceLine.objects.select_for_update().get(pk=spec["line_id"], invoice=inv)
        amt = Decimal(str(spec["amount"]))
        if amt <= 0 or amt > line.amount - line.refunded:
            raise BusinessError("bad_amount", f"Refund for line {line.pk} exceeds what was paid")
        sessions = int(spec.get("return_sessions") or 0)
        units = int(spec.get("return_units") or 0)
        if sessions and line.item_type in (InvoiceLine.ItemType.PACKAGE, InvoiceLine.ItemType.SERVICE):
            _take_back_sessions(line, sessions, by)
        if units and line.item_type == InvoiceLine.ItemType.PRODUCT and line.product_id:
            _return_units(inv, line, units, by)
        if line.item_type == InvoiceLine.ItemType.SERVICE and line.service_id and line.service.is_deposit \
                and inv.status == Invoice.Status.PAID:
            from sales import deposits
            deposits.refund_deposit_line(line, amt, by)     # refused if she has already used it
        RefundLine.objects.create(refund=rf, line=line, amount=amt, return_sessions=sessions, return_units=units)
        InvoiceLine.objects.filter(pk=line.pk).update(refunded=F("refunded") + amt)
        total += amt
    if total > inv.paid_amount - inv.refunded:
        raise BusinessError("bad_amount", f"Only {currency.fmt(inv.paid_amount - inv.refunded)} was received and not refunded yet")
    rf.amount = total
    rf.is_full = (inv.refunded + total) >= inv.paid_amount
    rf.save(update_fields=["amount", "is_full"])
    inv.refunded += total
    inv.save(update_fields=["refunded"])
    if method == Refund.Method.ORIGINAL and inv.client_id and inv.payments.filter(method=Payment.Method.DEPOSIT).exists():
        from sales import deposits
        back = deposits.return_used(inv, total, by)         # the part paid with her deposit goes back into it
        rf.provider_ref = f"deposit {back}"
        rf.save(update_fields=["provider_ref"])
    elif method == Refund.Method.WALLET and inv.client_id:
        from people.models import Client
        Client.objects.filter(pk=inv.client_id).update(wallet_balance=F("wallet_balance") + total)
    elif method == Refund.Method.ORIGINAL and inv.client_id and inv.payments.filter(method=Payment.Method.WALLET).exists():
        # paid (partly) from her wallet: that part goes back into the wallet
        from django.db.models import Sum
        from people.models import Client
        from_wallet = inv.payments.filter(method=Payment.Method.WALLET).aggregate(s=Sum("amount"))["s"] or 0
        back = min(total, from_wallet)
        Client.objects.filter(pk=inv.client_id).update(wallet_balance=F("wallet_balance") + back)
        rf.provider_ref = f"wallet {back}"
        rf.save(update_fields=["provider_ref"])
    elif method == Refund.Method.ORIGINAL:
        # Paid online through Stripe → the money goes back through Stripe automatically. Paid at the desk (cash,
        # terminal) → staff hand it back the same way, as before.
        online = inv.payments.filter(provider_ref__startswith="pi_").first()
        if online:
            from sales.payments import StripeProvider
            rf.provider_ref = StripeProvider().refund(online, total, rf.pk)
            rf.save(update_fields=["provider_ref"])
    audit.log("refund." + ("full" if rf.is_full else "partial"), actor=by, outlet=inv.outlet_id, entity="Invoice",
              entity_id=inv.pk, after={"amount": total, "method": method, "reason": reason}, pin_used=how == "pin")
    if inv.client_id:
        notify(inv.client.user, "refund", "Refund processed", f"{currency.fmt(total, inv.currency)} to your {rf.get_method_display().lower()}")
    return rf
