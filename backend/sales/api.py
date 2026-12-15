from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.errors import BusinessError
from core.models import Outlet, Role
from core.permissions import HasCap, IsInternal
from people.models import Client
from sales import services
from sales.models import Invoice, InvoiceLine, PriceOverrideRequest, Refund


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
