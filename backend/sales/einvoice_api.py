"""e-Invoice (LHDN MyInvois) endpoints for HQ / Accounts."""
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from core import audit
from core.errors import BusinessError
from core.models import SystemSetting
from core.permissions import HasCap
from sales import einvoice as E
from sales import myinvois as M
from sales.models import EInvoice


class EInvoiceSerializer(serializers.ModelSerializer):
    link = serializers.SerializerMethodField()
    invoice_codes = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source="created_by.name", default=None)

    class Meta:
        model = EInvoice
        fields = ["id", "kind", "code", "env", "version", "period_start", "period_end", "buyer", "total", "line_count",
                  "status", "submission_uid", "uuid", "long_id", "errors", "created_at", "submitted_at", "validated_at",
                  "cancelled_at", "cancel_reason", "checked_at", "link", "invoice_codes", "can_cancel", "created_by_name"]

    def get_link(self, d):
        return M.share_link(d.uuid, d.long_id) if d.status == EInvoice.Status.VALID else ""

    def get_invoice_codes(self, d):
        if d.kind == EInvoice.Kind.INDIVIDUAL:
            return list(d.invoices.values_list("code", flat=True)[:1])
        return []

    def get_can_cancel(self, d):
        from django.utils import timezone
        from datetime import timedelta
        return bool(d.status == EInvoice.Status.VALID and d.validated_at
                    and timezone.now() - d.validated_at < timedelta(hours=E.CANCEL_HOURS))


class EInvoiceViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = EInvoiceSerializer
    permission_classes = [HasCap.of("einvoice.manage")]
    filterset_fields = {"kind": ["exact"], "status": ["exact"]}

    def get_queryset(self):
        return EInvoice.objects.select_related("created_by").defer("document")

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        doc = E.refresh(self.get_object(), wait=True)
        return Response(self.get_serializer(doc).data)

    @action(detail=True, methods=["post"])
    def resend(self, request, pk=None):
        """Send again after fixing the company details (a failed / rejected / invalid document is rebuilt)."""
        doc = self.get_object()
        if doc.status not in (EInvoice.Status.FAILED,):
            raise BusinessError("cannot_resend", "Only a document that couldn't be sent can be sent again. For one LHDN "
                                                 "rejected, fix the details and issue it again.")
        doc = E.submit(doc)
        audit.log("einvoice.resend", actor=request.user, entity="EInvoice", entity_id=doc.pk, after={"code": doc.code})
        return Response(self.get_serializer(doc).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        doc = E.cancel(self.get_object(), request.data.get("reason", ""), request.user)
        return Response(self.get_serializer(doc).data)


def _ym(request):
    try:
        y, m = int(request.data.get("year") or request.query_params.get("year")), int(
            request.data.get("month") or request.query_params.get("month"))
        assert 1 <= m <= 12 and 2020 <= y <= 2100
        return y, m
    except (TypeError, ValueError, AssertionError):
        raise BusinessError("bad_month", "Choose a month")


@api_view(["GET"])
@permission_classes([HasCap.of("einvoice.manage", "einvoice.issue")])
def einvoice_status(request):
    info = E.status_info()
    if not request.user.has_cap("einvoice.manage"):
        info.pop("supplier", None)
    return Response(info)


@api_view(["POST"])
@permission_classes([HasCap.of("einvoice.manage")])
def einvoice_test(request):
    """Check the Client ID / Secret by getting a token from MyInvois."""
    try:
        M.Client().token(force=True)
    except M.MyInvoisError as e:
        raise BusinessError("einvoice_connection", str(e))
    audit.log("einvoice.test_connection", actor=request.user, after={"env": M.env()})
    return Response({"ok": True, "env": M.env()})


FIELDS = ["name", "tin", "brn", "sst", "ttx", "msic", "activity", "phone", "email", "tax_type", "tax_reason"]
ADDR = ["line1", "line2", "line3", "city", "postcode", "state", "country"]


@api_view(["PUT"])
@permission_classes([HasCap.of("einvoice.manage")])
def einvoice_company(request):
    before = E.supplier()
    new = dict(before)
    for k in FIELDS:
        if k in request.data:
            new[k] = str(request.data.get(k) or "").strip()[:300]
    addr = dict(before.get("address") or {})
    for k in ADDR:
        if k in (request.data.get("address") or {}):
            addr[k] = str(request.data["address"].get(k) or "").strip()[:150]
    new["address"] = addr
    if new.get("tin"):
        new["tin"] = new["tin"].upper().replace(" ", "")
    if new.get("tax_type") not in ("06", "E"):
        new["tax_type"] = "06"
    if addr.get("state") and addr["state"] not in M.STATES:
        raise BusinessError("bad_state", "Choose the state from the list")
    SystemSetting.objects.update_or_create(key="EINVOICE", defaults={"value": new})
    from django.core.cache import cache
    cache.delete("setting:EINVOICE")
    audit.log("einvoice.company_details", actor=request.user, before=before, after=new)
    return Response(E.status_info())


@api_view(["GET", "POST"])
@permission_classes([HasCap.of("einvoice.manage")])
def einvoice_consolidate(request):
    """?year=&month= for the month, or ?week=YYYY-MM-DD for that week (Monday–Sunday, within its month)."""
    wk = request.data.get("week") or request.query_params.get("week")
    if wk:
        from datetime import date as _date
        try:
            start, end = E.week_range(_date.fromisoformat(str(wk)[:10]))
        except ValueError:
            raise BusinessError("bad_week", "Choose a day in the week")
    else:
        y, m = _ym(request)
        start, end = E.month_range(y, m)
    if request.method == "GET":
        return Response(E.consolidation_preview(start, end))
    docs = E.consolidate(start, end, request.user)
    return Response({"documents": EInvoiceSerializer(docs, many=True).data, **E.consolidation_preview(start, end)})
