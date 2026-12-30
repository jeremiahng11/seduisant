"""Payment types (Cash, Credit card, MBB 12MTH, TNGO…) and banks: listed for staff, managed by HQ."""
from rest_framework import serializers, viewsets
from rest_framework.permissions import SAFE_METHODS

from core import audit
from core.permissions import HasCap, IsInternal
from sales.models import Bank, PaymentType


class BankSerializer(serializers.ModelSerializer):
    class Meta:
        model = Bank
        fields = ["id", "name", "active", "sort"]


class PaymentTypeSerializer(serializers.ModelSerializer):
    bank_name = serializers.CharField(source="bank.name", read_only=True, default=None)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    card_details = serializers.BooleanField(read_only=True)
    used = serializers.SerializerMethodField()

    def get_used(self, pt):
        return pt.payments.exists() if self.context.get("all") else None

    def validate_name(self, v):
        return v.strip().upper()

    class Meta:
        model = PaymentType
        fields = ["id", "name", "kind", "kind_label", "active", "months", "bank", "bank_name", "sort", "card_details", "used"]


class _Setup(viewsets.ModelViewSet):
    """Everyone internal can list (active only); payments.setup sees all (?all=1) and edits. Audited."""
    entity = ""

    def get_permissions(self):
        return [IsInternal()] if self.request.method in SAFE_METHODS else [HasCap.of("payments.setup")()]

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "all": self._all()}

    def _all(self):
        return self.request.query_params.get("all") and self.request.user.has_cap("payments.setup")

    def get_queryset(self):
        qs = self.queryset.all()
        return qs if self._all() else qs.filter(active=True)

    def perform_create(self, ser):
        o = ser.save()
        audit.log(f"{self.entity}.create", entity=self.entity, entity_id=o.pk, after=ser.data)

    def perform_update(self, ser):
        before = self.get_serializer(ser.instance).data
        o = ser.save()
        audit.log(f"{self.entity}.update", entity=self.entity, entity_id=o.pk, before=before, after=ser.data)

    def perform_destroy(self, o):
        from core.errors import BusinessError
        if self.entity == "PaymentType" and o.payments.exists():
            raise BusinessError("in_use", "Payments were taken with this type. Switch it off instead.")
        audit.log(f"{self.entity}.delete", entity=self.entity, entity_id=o.pk, before={"name": o.name})
        o.delete()


class PaymentTypeViewSet(_Setup):
    queryset = PaymentType.objects.select_related("bank")
    serializer_class = PaymentTypeSerializer
    entity = "PaymentType"
    pagination_class = None


class BankViewSet(_Setup):
    queryset = Bank.objects.all()
    serializer_class = BankSerializer
    entity = "Bank"
    pagination_class = None
