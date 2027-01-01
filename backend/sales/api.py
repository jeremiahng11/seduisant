from decimal import Decimal
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.errors import BusinessError
from core.models import Outlet, Role
from core.permissions import HasCap, IsInternal
from people.models import Client
from sales import services
from django.db import transaction
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import MultiPartParser

from core import audit
from sales.models import Invoice, InvoiceLine, PriceOverrideRequest, ProductCollection, ProductOwed, Refund


class LineSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    units = serializers.IntegerField(read_only=True)
    credits = serializers.SerializerMethodField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    sessions_unused = serializers.SerializerMethodField()
    units_returned = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceLine
        fields = ["id", "item_type", "name", "description", "qty", "unit_price", "min_price", "max_price",
                  "list_price", "usual_price", "discount_total", "marked_up_from", "trial_credit", "discount_percent", "discount_amount", "voucher", "promo_campaign", "combo", "product_set", "set_group", "units", "price_status", "refunded", "credits",
                  "amount", "sessions_unused", "units_returned"]

    def to_representation(self, line):
        d = super().to_representation(line)
        req = self.context.get("request")
        from sales.discount import sees_full_prices
        if not sees_full_prices(getattr(req, "user", None)):
            d.pop("min_price", None)
        return d

    def get_name(self, line):
        return line.item.name

    def get_sessions_unused(self, line):
        if line.item_type not in (InvoiceLine.ItemType.PACKAGE, InvoiceLine.ItemType.SERVICE):
            return None
        from people.models import PackageBalance
        bals = PackageBalance.objects.filter(invoice_line=line)
        if line.item_type == InvoiceLine.ItemType.SERVICE and not bals.exists():
            return None
        return sum(b.sessions_left + b.sessions_locked for b in bals)

    def get_units_returned(self, line):
        return sum(r.return_units for r in line.refund_lines.all())

    def get_credits(self, line):
        return [{"staff": c.staff_id, "name": c.staff.user.name, "share": c.share} for c in line.credits.all()]


class InvoiceSerializer(serializers.ModelSerializer):
    lines = LineSerializer(many=True, read_only=True)
    client_name = serializers.CharField(source="client.user.name", default=None)
    client_code = serializers.CharField(source="client.code", default=None)
    outlet_name = serializers.CharField(source="outlet.name")
    einvoice = serializers.SerializerMethodField()
    client_wallet = serializers.DecimalField(source="client.wallet_balance", max_digits=10, decimal_places=2,
                                             default=None, read_only=True)
    client_deposit = serializers.DecimalField(source="client.deposit_balance", max_digits=10, decimal_places=2,
                                              default=None, read_only=True)
    has_deposit_lines = serializers.SerializerMethodField()

    def get_has_deposit_lines(self, inv):
        return any(l.service_id and l.service.is_deposit for l in inv.lines.all())

    class Meta:
        model = Invoice
        fields = ["id", "code", "outlet", "outlet_name", "client", "client_name", "client_code", "appointment", "channel",
                  "status", "currency", "total", "refunded", "created_at", "paid_at", "backdated", "due_date", "notes", "sent_at",
                  "payment_method", "rounding", "lines", "einvoice", "paid_online", "paid_amount", "balance", "refund_status",
                  "instalments_allowed", "payments", "client_wallet", "client_deposit", "has_deposit_lines"]

    paid_online = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()
    refund_status = serializers.SerializerMethodField()
    instalments_allowed = serializers.SerializerMethodField()

    payments = serializers.SerializerMethodField()

    def get_payments(self, inv):
        """Every payment received for this invoice (instalments too), oldest first."""
        out, running = [], Decimal("0")
        for p in sorted(inv.payments.all(), key=lambda x: x.at):
            if p.method == "PACKAGE":
                continue
            running += p.amount
            from sales.payment_types import describe
            out.append({"id": p.pk, "at": p.at, "method": p.label, "details": describe(p), "amount": str(p.amount),
                        "method_code": p.method, "payment_type": p.payment_type_id, "card_type": p.card_type,
                        "bank": p.bank_id, "bank_name": p.bank_name, "approval_code": p.approval_code, "remarks": p.remarks,
                        "trace": p.provider_ref if not p.provider_ref.startswith(("pi_", "desk")) else "",
                        "editable": p.method not in ("WALLET", "DEPOSIT", "FOC") and not p.provider_ref.startswith("pi_"),
                        "ref": p.provider_ref if not p.provider_ref.startswith(("pi_", "desk")) else "",
                        "balance_after": str(inv.total - running)})
        return out

    def get_balance(self, inv):
        return str(inv.total - inv.paid_amount) if inv.status != Invoice.Status.VOID else "0.00"

    def get_refund_status(self, inv):
        if inv.refunded and inv.refunded >= inv.total:
            return "REFUNDED"
        return "PARTLY_REFUNDED" if inv.refunded else ""

    def get_instalments_allowed(self, inv):
        return bool(inv.client_id) and bool(list(inv.lines.all()))

    def get_paid_online(self, inv):
        return any(p.provider_ref.startswith("pi_") for p in inv.payments.all())

    def get_einvoice(self, inv):
        d = inv.einvoice
        if not d:
            return None
        from sales.myinvois import share_link
        return {"id": d.id, "kind": d.kind, "status": d.status, "code": d.code, "uuid": d.uuid,
                "link": share_link(d.uuid, d.long_id) if d.status == "VALID" else ""}


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = InvoiceSerializer
    filterset_fields = {"outlet": ["exact"], "status": ["exact"], "client": ["exact"], "paid_at": ["date__gte", "date__lte"]}

    def get_queryset(self):
        qs = self._scoped()
        q = (self.request.query_params.get("q") or "").strip()
        if q and self.action == "list":
            from django.db.models import Q as _Q
            from core.api import normalise_phone
            cond = (_Q(code__icontains=q) | _Q(client__code__icontains=q) | _Q(client__user__name__icontains=q)
                    | _Q(client__membership_no__iexact=q) | _Q(client__legacy_code__icontains=q)
                    | _Q(payments__provider_ref__icontains=q) | _Q(einvoice__code__icontains=q))
            digits = "".join(ch for ch in q if ch.isdigit())
            if len(digits) >= 6:
                try:
                    cond |= _Q(client__user__phone=normalise_phone(q))
                except Exception:
                    pass
                cond |= _Q(client__user__phone__endswith=digits[-8:]) | _Q(client__contact_phone__endswith=digits[-8:])
            qs = qs.filter(cond).distinct()
        return qs

    def _scoped(self):
        u = self.request.user
        qs = Invoice.objects.select_related("client__user", "outlet", "einvoice").prefetch_related(
            "lines__credits__staff__user", "lines__service", "lines__package", "lines__product", "payments__payment_type")
        if u.role == Role.CLIENT:
            from django.db.models import Q as _Q
            return qs.filter(client__user=u).filter(
                _Q(status=Invoice.Status.PAID) | _Q(status__in=[Invoice.Status.UNPAID, Invoice.Status.VOID], sent_at__isnull=False))
        if u.has_cap("bookings.all") or u.has_cap("reports.group"):
            return qs
        if u.has_cap("bookings.outlet") and u.outlet_id:
            return qs.filter(outlet_id=u.outlet_id)
        if u.has_cap("sales.pos") or u.has_cap("invoices.create"):
            # beauticians and HQ staff without outlet access: the invoices they made, and their own clients'
            from django.db.models import Q as _Q
            sp = getattr(u, "staff_profile", None)
            mine = _Q(created_by=u)
            if sp is not None:
                mine |= _Q(client__consultant=sp) | _Q(lines__credits__staff=sp)
            return qs.filter(mine).distinct()
        raise BusinessError("forbidden", "No access", 403)

    def create(self, request):
        """New invoice (or desk sale). Prices are checked against each item's approved range."""
        if not (request.user.has_cap("invoices.create") or request.user.has_cap("sales.pos")):
            raise BusinessError("forbidden", "You don't have access to invoicing. Ask HQ (Access control).", 403)
        d = request.data
        outlet = Outlet.objects.filter(pk=d.get("outlet") or request.user.outlet_id).first()
        if outlet is None:
            raise BusinessError("outlet_required", "Choose the outlet this invoice is from.")
        # outlet staff invoice for their own outlet; HQ staff (no outlet) for any outlet
        if request.user.outlet_id and not request.user.has_cap("bookings.all") and outlet.pk != request.user.outlet_id:
            raise BusinessError("forbidden", "Not your outlet", 403)
        client = Client.objects.filter(pk=d.get("client")).first()
        due = None
        if d.get("due_date"):
            from datetime import date as _d
            due = _d.fromisoformat(str(d["due_date"])[:10])
        from django.db import transaction as _tx
        from django.utils import timezone as _tz
        from core import audit as _audit, pins as _pins
        when = _pins.backdate_when(d.get("sale_date"), "sale date")
        if when is not None and _tz.localtime(when).date() >= _tz.localdate():
            when = None                                   # today: nothing to back-date
        with _tx.atomic():
            if when is not None:
                _pins.authorise_backdate(request.user, outlet.pk, d.get("pin"), "sale", when)
            inv = services.create_invoice(outlet=outlet, client=client, channel="POS", lines=d.get("lines") or [],
                                          by=request.user, due_date=due, notes=d.get("notes", ""), staff_pricing=True)
            if when is not None:
                type(inv).objects.filter(pk=inv.pk).update(created_at=when, backdated=True)
                if inv.status == "PAID":
                    type(inv).objects.filter(pk=inv.pk).update(paid_at=when)
                    inv.payments.update(at=when)
                _audit.log("invoice.backdate", actor=request.user, outlet=outlet, entity="Invoice", entity_id=inv.pk,
                           after={"code": inv.code, "dated": when},
                           pin_used=request.user.role not in ("OWNER", "HQ_ADMIN"))
                inv.refresh_from_db()
            b = d.get("booking")
            if not b and not d.get("appointment"):
                services.issue_service_sessions(inv, request.user)     # 5 × a treatment: her balance (locked until paid)
            if b:
                # book the treatment slot together with the invoice (paid at the outlet with the invoice)
                from bookings.services import book_for_invoice
                from people.models import StaffProfile
                from django.utils.dateparse import parse_datetime
                th = StaffProfile.objects.select_related("user").filter(pk=b.get("therapist"), user__is_active=True).first()
                start, end = parse_datetime(str(b.get("start", ""))), parse_datetime(str(b.get("end", "")))
                if b.get("therapist") and not th:
                    raise BusinessError("therapist_required", "Choose the beautician for the booking")
                if not start or not end:
                    raise BusinessError("bad_time", "Choose the booking date, start and end time")
                book_for_invoice(inv, th, start, end, request.user, pin=b.get("pin") or d.get("pin"), notes=b.get("notes", ""),
                                 sessions=b.get("sessions"), backdate=bool(b.get("backdate") or when))
                inv.refresh_from_db()
            elif d.get("appointment"):
                # the invoice for a booking made before she chose her treatment
                from bookings.models import Appointment
                from bookings.services import attach_invoice
                appt = Appointment.objects.filter(pk=d["appointment"]).first()
                if appt is None:
                    raise BusinessError("not_found", "That booking doesn't exist", 404)
                attach_invoice(appt, inv, request.user)
                inv.refresh_from_db()
        return Response(InvoiceSerializer(inv, context={"request": request}).data, status=201)

    @action(detail=True, methods=["post"], url_path="credits", permission_classes=[HasCap.of("bookings.all", "staff.outlet")])
    def credits(self, request, pk=None):
        """Admin or the outlet manager change who gets the sales credit (commission) on an invoice.
        {lines: [{line, credits: [{staff_id, share}]}]} or {all: [{staff_id, share}]} for every item. Audited."""
        inv = self.get_object()
        services.set_credits(inv, request.data, request.user)
        inv.refresh_from_db()
        return Response(InvoiceSerializer(inv, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="einvoice", permission_classes=[HasCap.of("einvoice.issue")])
    def einvoice(self, request, pk=None):
        """The client asked for an LHDN e-Invoice for this paid sale: send it with her tax details."""
        from sales import einvoice as E
        inv = self.get_object()
        doc = E.issue_for_invoice(inv, request.data.get("buyer") or {}, request.user)
        from sales.einvoice_api import EInvoiceSerializer
        return Response(EInvoiceSerializer(doc).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """Printable invoice. Staff of the outlet, HQ, and the client it belongs to can download it."""
        from django.http import HttpResponse
        from sales.invoice_pdf import render
        inv = self.get_object()
        audit.log("invoice.pdf_download", entity="Invoice", entity_id=inv.pk, outlet=inv.outlet_id,
                  after={"code": inv.code})
        resp = HttpResponse(render(inv, _pdf_lang(request)), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="Seduisant_{inv.code}.pdf"'
        return resp

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("invoices.create", "sales.pos")])
    def send(self, request, pk=None):
        """Put the invoice in the client's app and notify her."""
        from django.utils import timezone
        from core.notify import notify
        inv = self.get_object()
        if inv.client is None:
            raise BusinessError("no_client", "This invoice has no client to send it to.")
        if inv.status not in (Invoice.Status.UNPAID, Invoice.Status.PAID):
            raise BusinessError("not_ready", "Only invoices ready for payment (or paid receipts) can be sent.")
        due = f", due {inv.due_date:%d %b}" if inv.due_date else ""
        title = f"Invoice {inv.code}" if inv.status == Invoice.Status.UNPAID else f"Receipt {inv.code}"
        body = (f"{inv.currency} {inv.total:,.2f}{due}. Open Me → Invoices to view and pay." if inv.status == Invoice.Status.UNPAID
                else f"{inv.currency} {inv.total:,.2f}, paid. Thank you.")
        notify(inv.client.user, "invoice", title, body, invoice=inv.pk)
        inv.sent_at = timezone.now()
        inv.save(update_fields=["sent_at"])
        audit.log("invoice.send", entity="Invoice", entity_id=inv.pk, outlet=inv.outlet_id,
                  after={"code": inv.code, "client": inv.client.code})
        return Response(InvoiceSerializer(inv).data)

    @action(detail=True, methods=["post"])
    def checkout(self, request, pk=None):
        """The client pays her own invoice online in the app."""
        from sales.payments import provider
        inv = self.get_object()
        if request.user.role != Role.CLIENT or inv.client is None or inv.client.user_id != request.user.pk:
            raise BusinessError("forbidden", "Only the client can pay this invoice online.", 403)
        from core import conf
        if not conf.get("ONLINE_PAYMENTS"):
            raise BusinessError("pay_at_outlet", "Please pay at the outlet. Online payment isn't available yet.")
        if inv.status != Invoice.Status.UNPAID:
            raise BusinessError("not_payable", "This invoice can't be paid now." if inv.status != Invoice.Status.PAID
                                else "This invoice is already paid.")
        method = request.data.get("method", "FPX")
        co = provider().checkout(inv, method)
        if co.get("completed"):
            inv = services.mark_paid(inv, method, inv.total, co["ref"], by=request.user)
            return Response(InvoiceSerializer(inv).data)
        return Response(co)

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("pricing.approve", "refund.direct")])
    def void(self, request, pk=None):
        """Cancel an unpaid invoice (management). Paid invoices are refunded instead."""
        inv = self.get_object()
        reason = (request.data.get("reason") or "").strip()
        if inv.status in (Invoice.Status.PAID, Invoice.Status.VOID):
            raise BusinessError("not_voidable", "Paid invoices are refunded, not cancelled.")
        if not reason:
            raise BusinessError("reason_required", "Give a reason for cancelling the invoice.")
        before = inv.status
        inv.status = Invoice.Status.VOID
        inv.save(update_fields=["status"])
        services.void_service_sessions(inv, request.user)
        audit.log("invoice.void", entity="Invoice", entity_id=inv.pk, outlet=inv.outlet_id,
                  before={"status": before}, after={"status": "VOID", "reason": reason[:200], "code": inv.code})
        return Response(InvoiceSerializer(inv).data)

    @action(detail=True, methods=["post"], url_path=r"payments/(?P<payment_id>\d+)/method",
            permission_classes=[HasCap.of("payments.edit_method")])
    def change_payment_method(self, request, pk=None, payment_id=None):
        """Correct how a completed payment was made (amount, invoice number and commission unchanged)."""
        from sales import payment_types
        inv = self.get_object()
        p = inv.payments.filter(pk=payment_id).first()
        if p is None:
            raise BusinessError("not_found", "Payment not found", 404)
        payment_types.amend(p, request.data, request.data.get("reason"), request.user)
        return Response(self.get_serializer(Invoice.objects.get(pk=inv.pk)).data)

    @action(detail=True, methods=["get"], url_path="payment-changes")
    def payment_changes(self, request, pk=None):
        inv = self.get_object()
        return Response([{"id": a.id, "at": a.at, "payment": a.payment_id, "before": a.before_label, "after": a.after_label,
                          "reason": a.reason, "by": a.by.name if a.by else ""}
                         for a in inv.payment_amendments.select_related("by")])

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("sales.pos")])
    def pay(self, request, pk=None):
        d = request.data
        from core import pins as _pins
        inv = services.record_payment(self.get_object(), d.get("method", "CARD"), d.get("amount"), d.get("ref", ""),
                                      by=request.user, items=d.get("payments") or None, rounding=d.get("rounding"),
                                      paid_on=_pins.backdate_when(d.get("paid_on"), "payment date"), pin=d.get("pin"))
        return Response(InvoiceSerializer(inv, context={"request": request}).data)

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("refund.direct", "refund.with_pin")])
    def refund(self, request, pk=None):
        """Full or partial refund. HQ refunds directly; outlet staff need today's PIN."""
        inv = self.get_object()
        lines = request.data.get("lines")
        if request.data.get("full"):
            lines = services.full_refund_lines(inv, back_in_stock=request.data.get("back_in_stock", True))
        rf = services.refund(inv, request.user, lines=lines or [], method=request.data.get("method", Refund.Method.WALLET),
                             reason=request.data.get("reason", ""), pin=request.data.get("pin"))
        return Response({"refund": rf.pk, "amount": rf.amount, "is_full": rf.is_full, "authorisation": rf.authorisation})


class OverrideSerializer(serializers.ModelSerializer):
    item = serializers.CharField(source="line.item.name", read_only=True)
    min_price = serializers.DecimalField(source="line.min_price", max_digits=10, decimal_places=2, read_only=True)
    invoice = serializers.CharField(source="line.invoice.code", read_only=True)
    outlet = serializers.CharField(source="line.invoice.outlet.name", read_only=True)
    requested_by_name = serializers.CharField(source="requested_by.name", read_only=True)

    class Meta:
        model = PriceOverrideRequest
        fields = ["id", "item", "invoice", "outlet", "requested_price", "min_price", "reason", "status",
                  "requested_by_name", "created_at", "decided_at"]


class PriceOverrideViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = OverrideSerializer
    permission_classes = [IsInternal]
    filterset_fields = ["status"]

    def get_queryset(self):
        qs = PriceOverrideRequest.objects.select_related("line__invoice__outlet", "requested_by",
                                                         "line__service", "line__product", "line__package")
        u = self.request.user
        return qs if u.has_cap("pricing.approve") else qs.filter(requested_by=u)

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("pricing.approve")])
    def decide(self, request, pk=None):
        return Response(OverrideSerializer(services.decide_price_override(
            self.get_object(), request.user, bool(request.data.get("approve")))).data)


# ---------------------------------------------------------------- products owed to clients
class OwedSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    sku = serializers.CharField(source="product.sku", read_only=True)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True)
    client_name = serializers.CharField(source="client.user.name", read_only=True)
    client_code = serializers.CharField(source="client.code", read_only=True)

    class Meta:
        model = ProductOwed
        fields = ["id", "client", "client_name", "client_code", "product", "product_name", "sku", "outlet", "outlet_name",
                  "quantity", "collected", "value", "client_owing", "reference", "sold_at", "status", "source"]


class ProductOwedViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Products clients have paid for and not taken yet. Front desk hands them over with 'collect'."""
    serializer_class = OwedSerializer
    permission_classes = [HasCap.of("sales.pos")]

    def get_queryset(self):
        u = self.request.user
        qs = ProductOwed.objects.select_related("product", "outlet", "client__user")
        if not (u.has_cap("bookings.all") or u.has_cap("reports.group")):
            qs = qs.filter(outlet_id=u.outlet_id)
        p = self.request.query_params
        if p.get("client"):
            qs = qs.filter(client_id=p["client"])
        qs = qs.filter(status=p.get("status", ProductOwed.Status.ACTIVE))
        return qs.order_by("sold_at")

    @action(detail=True, methods=["post"])
    def collect(self, request, pk=None):
        with transaction.atomic():
            o = ProductOwed.objects.select_for_update().get(pk=self.get_object().pk)
            try:
                qty = int(request.data.get("quantity", 1))
            except (TypeError, ValueError):
                raise BusinessError("bad_quantity", "Enter how many items the client is taking.")
            if o.status != ProductOwed.Status.ACTIVE or qty < 1 or qty > o.quantity:
                raise BusinessError("bad_quantity", f"Only {o.quantity} left to collect.")
            unit = (o.value / (o.quantity + o.collected)) if (o.quantity + o.collected) else 0
            before = {"quantity": o.quantity, "collected": o.collected}
            o.quantity -= qty
            o.collected += qty
            o.value = (o.value - unit * qty).quantize(o.value) if o.quantity else 0
            if o.quantity == 0:
                o.status = ProductOwed.Status.COLLECTED
            o.save()
            ProductCollection.objects.create(owed=o, quantity=qty, by=request.user, note=request.data.get("note", "")[:200])
            from catalog import stock
            from core.models import Outlet
            at = Outlet.objects.filter(pk=request.user.outlet_id).first() or o.outlet
            stock.move(o.product, at, -qty, stock.K.SALE, request.user, reference=o.reference or "",
                       note=f"Collected by {o.client.code}", invoice=o.invoice, log=False)
            audit.log("product_owed.collect", actor=request.user, entity="ProductOwed", entity_id=o.pk, before=before,
                      after={"quantity": o.quantity, "collected": o.collected, "client": o.client.code,
                             "product": o.product.sku or o.product.name})
        return Response(OwedSerializer(o).data)


# ---------------------------------------------------------------- data import (Owner / HQ)
@api_view(["POST"])
@permission_classes([HasCap.of("settings.manage")])
@parser_classes([MultiPartParser])
def data_import(request):
    """Upload one or more files (field 'file', repeatable). Preview by default; dry_run=0 imports them all
    together, in the right order, all-or-nothing. Work happens on the background worker; poll the job."""
    from sales.models import ImportFile, ImportJob
    files = request.FILES.getlist("file")
    if not files:
        raise BusinessError("no_file", "Choose the files to upload.")
    if len(files) > MAX_FILES or sum(f.size for f in files) > MAX_MB * 1024 * 1024:
        raise BusinessError("too_big", f"Upload at most {MAX_FILES} files and {MAX_MB} MB at a time. "
                                       "You can import in several rounds: customers first, then the rest.")
    dry = str(request.data.get("dry_run", "1")).lower() not in ("0", "false", "no")
    from sales import legacy
    seen, kinds = {}, []
    for f in files:                     # recognise each report now, so a wrong file is reported straight away
        raw = f.read()
        kind = legacy.detect(f.name, raw)
        if kind is None:
            raise BusinessError("unknown_file", f"{f.name}: this isn't one of the old system's reports (or the staff "
                                                "template). Export it again from the old system and upload it as is.")
        if kind in seen:
            raise BusinessError("duplicate_file", f"{seen[kind]} and {f.name} are the same kind of report "
                                                  f"({legacy.LABEL.get(kind, kind)}). Choose one of them.")
        seen[kind] = f.name
        kinds.append(kind)
        f.seek(0)
    job = ImportJob.objects.create(created_by=request.user, dry_run=dry, filenames=[f.name for f in files])
    for f, kind in zip(files, kinds):
        ImportFile.objects.create(job=job, name=f.name[:255], size=f.size, kind=kind, data=f.read())

    def enqueue():
        # Imports run in the API process (2 GB) rather than on the small worker; see tasks.start_here.
        from sales.tasks import start_here
        start_here(job.pk)
    transaction.on_commit(enqueue)
    job.refresh_from_db()
    return Response(_job_json(job), status=202)


MAX_FILES, MAX_MB = 20, 150


def _job_json(job):
    from sales.tasks import get_progress
    return {"id": job.pk, "status": job.status, "dry_run": job.dry_run, "filenames": job.filenames,
            "created_at": job.created_at, "result": job.result, "error": job.error,
            "progress": get_progress(job.pk) if job.status in ("QUEUED", "RUNNING") else ""}


@api_view(["GET"])
@permission_classes([HasCap.of("settings.manage")])
def import_job(request, job_id):
    from sales.models import ImportJob
    job = ImportJob.objects.filter(pk=job_id).first()
    if job is None or (job.created_by_id != request.user.pk and not request.user.has_cap("payroll.manage")):
        raise BusinessError("not_found", "Import not found.", 404)
    from sales.tasks import nudge
    nudge(job)
    job.refresh_from_db()
    return Response(_job_json(job))


@api_view(["GET"])
@permission_classes([HasCap.of("settings.manage")])
def staff_template(request):
    from django.http import HttpResponse
    from core.staff_template import build
    names = sorted(set(Client.objects.exclude(legacy_consultant="").filter(consultant__isnull=True)
                       .values_list("legacy_consultant", flat=True)))
    resp = HttpResponse(build(names), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="Seduisant_Staff_Template.xlsx"'
    return resp


def _pdf_lang(request):
    """?lang=en|zh, else the viewer's own language (EN | 中文 switch)."""
    lang = str(request.query_params.get("lang") or getattr(request.user, "language", "en") or "en").lower()
    return lang if lang in ("en", "zh") else "en"
