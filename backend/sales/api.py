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
    credits = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceLine
        fields = ["id", "item_type", "name", "qty", "unit_price", "min_price", "max_price", "promo_campaign",
                  "price_status", "refunded", "credits"]

    def get_name(self, line):
        return line.item.name

    def get_credits(self, line):
        return [{"staff": c.staff_id, "name": c.staff.user.name, "share": c.share} for c in line.credits.all()]


class InvoiceSerializer(serializers.ModelSerializer):
    lines = LineSerializer(many=True, read_only=True)
    client_name = serializers.CharField(source="client.user.name", default=None)
    outlet_name = serializers.CharField(source="outlet.name")

    class Meta:
        model = Invoice
        fields = ["id", "code", "outlet", "outlet_name", "client", "client_name", "appointment", "channel", "status", "currency",
                  "total", "refunded", "created_at", "paid_at", "lines"]


class InvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = InvoiceSerializer
    filterset_fields = {"outlet": ["exact"], "status": ["exact"], "paid_at": ["date__gte", "date__lte"]}

    def get_queryset(self):
        u = self.request.user
        qs = Invoice.objects.select_related("client__user", "outlet").prefetch_related(
            "lines__credits__staff__user", "lines__service", "lines__package", "lines__product")
        if u.role == Role.CLIENT:
            return qs.filter(client__user=u)
        if u.has_cap("bookings.all") or u.has_cap("reports.group"):
            return qs
        if u.has_cap("sales.pos"):
            return qs.filter(outlet_id=u.outlet_id)
        raise BusinessError("forbidden", "No access", 403)

    def create(self, request):
        """POS sale. Prices are checked against each item's approved range."""
        request.user.require("sales.pos")
        d = request.data
        outlet = Outlet.objects.get(pk=d.get("outlet") or request.user.outlet_id)
        if not request.user.has_cap("bookings.all") and outlet.pk != request.user.outlet_id:
            raise BusinessError("forbidden", "Not your outlet", 403)
        client = Client.objects.filter(pk=d.get("client")).first()
        inv = services.create_invoice(outlet=outlet, client=client, channel="POS", lines=d["lines"], by=request.user)
        return Response(InvoiceSerializer(inv).data, status=201)

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("sales.pos")])
    def pay(self, request, pk=None):
        inv = services.mark_paid(self.get_object(), request.data.get("method", "CARD"), request.data.get("amount"),
                                 request.data.get("ref", ""), by=request.user)
        return Response(InvoiceSerializer(inv).data)

    @action(detail=True, methods=["post"], permission_classes=[HasCap.of("refund.direct", "refund.with_pin")])
    def refund(self, request, pk=None):
        """Full or partial refund. HQ refunds directly; outlet staff need today's PIN."""
        inv = self.get_object()
        lines = request.data.get("lines")
        if request.data.get("full"):
            lines = [{"line_id": l.pk, "amount": l.amount - l.refunded} for l in inv.lines.all() if l.amount > l.refunded]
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
    import base64
    from sales.models import ImportJob
    from sales.tasks import run_import_job
    files = request.FILES.getlist("file")
    if not files:
        raise BusinessError("no_file", "Choose the files to upload.")
    if len(files) > 6 or sum(f.size for f in files) > 40 * 1024 * 1024:
        raise BusinessError("too_big", "Upload at most 6 files and 40 MB at a time.")
    dry = str(request.data.get("dry_run", "1")).lower() not in ("0", "false", "no")
    job = ImportJob.objects.create(created_by=request.user, dry_run=dry, filenames=[f.name for f in files],
                                   files=[{"name": f.name, "data": base64.b64encode(f.read()).decode()} for f in files])

    def enqueue():
        try:
            run_import_job.delay(job.pk)
        except Exception:      # broker/worker unreachable: say so instead of leaving the job waiting forever
            ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.QUEUED).update(
                status=ImportJob.Status.FAILED, files=[],
                error="The background worker isn't reachable, so nothing was imported. Check that seduisant-worker "
                      "and seduisant-redis are running on Render, then try again.")
    transaction.on_commit(enqueue)
    job.refresh_from_db()
    return Response(_job_json(job), status=202)


def _job_json(job):
    return {"id": job.pk, "status": job.status, "dry_run": job.dry_run, "filenames": job.filenames,
            "created_at": job.created_at, "result": job.result, "error": job.error}


@api_view(["GET"])
@permission_classes([HasCap.of("settings.manage")])
def import_job(request, job_id):
    from sales.models import ImportJob
    job = ImportJob.objects.filter(pk=job_id).first()
    if job is None or (job.created_by_id != request.user.pk and not request.user.has_cap("payroll.manage")):
        raise BusinessError("not_found", "Import not found.", 404)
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
