from decimal import Decimal
from django.utils import timezone

from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from compensation import services
from compensation.models import (CommissionRule, CommissionStatement, MonthlyTarget, PayItem, Payslip, SalaryProfile)
from core import audit
from core.errors import BusinessError
from core.permissions import HasCap, IsInternal
from people.models import StaffProfile


class RuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommissionRule
        fields = "__all__"


class RuleViewSet(viewsets.ModelViewSet):
    """Rates only — no amounts. Editable by commission.rules (HQ Admin, Owner)."""

    serializer_class = RuleSerializer
    permission_classes = [HasCap.of("commission.rules")]
    queryset = CommissionRule.objects.all().order_by("scope", "item_type")
    filterset_fields = ["scope", "item_type", "service", "product", "package", "group", "staff"]

    def perform_create(self, ser):
        r = ser.save()
        audit.log("commission.rule.create", entity="CommissionRule", entity_id=r.pk, after=ser.data)

    def perform_update(self, ser):
        before = RuleSerializer(ser.instance).data
        r = ser.save()
        audit.log("commission.rule.update", entity="CommissionRule", entity_id=r.pk, before=before, after=ser.data)


class TargetSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = MonthlyTarget
        fields = "__all__"


class TargetViewSet(viewsets.ModelViewSet):
    serializer_class = TargetSerializer
    permission_classes = [HasCap.of("commission.rules")]
    queryset = MonthlyTarget.objects.select_related("staff__user")
    filterset_fields = ["year", "month", "staff"]


class StatementSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = CommissionStatement
        fields = "__all__"


class StatementViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """All statements: payroll.view only (Owner by default — never Accounts). Staff use /mine."""

    serializer_class = StatementSerializer
    permission_classes = [HasCap.of("payroll.view")]
    queryset = CommissionStatement.objects.select_related("staff__user")
    filterset_fields = ["year", "month", "staff", "status"]

    @action(detail=False, methods=["post"], permission_classes=[HasCap.of("payroll.manage")])
    def compute(self, request):
        y, m = int(request.data["year"]), int(request.data["month"])
        qs = StaffProfile.objects.filter(user__is_active=True)
        if request.data.get("staff"):
            qs = qs.filter(pk=request.data["staff"])
        out = [services.compute_statement(sp, y, m) for sp in qs]
        audit.log("payroll.commission_compute", after={"year": y, "month": m, "count": len(out)})
        return Response(StatementSerializer(out, many=True).data)

    @action(detail=False, methods=["get"], permission_classes=[IsInternal])
    def mine(self, request):
        """A staff member's own commission & service points — live preview for the month."""
        sp = getattr(request.user, "staff_profile", None)
        if sp is None:
            raise BusinessError("not_staff", "Only staff have a commission statement", 403)
        today = timezone.localdate()
        y, m = int(request.query_params.get("year") or today.year), int(request.query_params.get("month") or today.month)
        data = services.compute_statement(sp, y, m, save=False)
        return Response({k: (str(v) if isinstance(v, Decimal) else v) for k, v in data.items()})


@api_view(["POST"])
@permission_classes([HasCap.of("commission.rules", "payroll.view")])
def calculator(request):
    """Try the formula with any numbers (no database). Matches the policy document example."""
    d = request.data
    res = services.calculate(services.CommissionInput(
        monthly_sales=Decimal(str(d["monthly_sales"])),
        normal_commission=Decimal(str(d["monthly_sales"])) * Decimal(str(d["rate_percent"])) / 100,
        normal_service_points=Decimal(str(d.get("normal_service_points", 0))),
        target=Decimal(str(d["target"])) if d.get("target") not in (None, "") else None,
        total_days=int(d["total_days"]), prorate_days=Decimal(str(d.get("ul_mc_days", 0))),
        factor_if_missed=Decimal(str(d.get("factor_if_missed", "0.5")))))
    return Response({"target_achieved": res.target_achieved, "applicable_factor": str(res.applicable_factor),
                     "actual_days": str(res.actual_days), "commission": str(res.commission),
                     "service_points": str(res.service_points)})


class SalarySerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = SalaryProfile
        fields = "__all__"


class SalaryViewSet(viewsets.ModelViewSet):
    """CONFIDENTIAL salary data."""

    serializer_class = SalarySerializer
    queryset = SalaryProfile.objects.select_related("staff__user")
    http_method_names = ["get", "post", "patch"]

    def get_permissions(self):
        cap = "payroll.view" if self.action in ("list", "retrieve") else "payroll.manage"
        return [HasCap.of(cap)()]

    def perform_create(self, ser):
        s = ser.save()
        audit.log("salary.set", entity="SalaryProfile", entity_id=s.pk)

    def perform_update(self, ser):
        fields = ("basic_salary", "fixed_allowance", "effective_from")
        before = {f: getattr(ser.instance, f, None) for f in fields}
        s = ser.save()
        audit.log("salary.change", entity="SalaryProfile", entity_id=s.pk, outlet=s.staff.user.outlet_id,
                  before={"staff": s.staff.user.name, **before}, after={f: getattr(s, f, None) for f in fields})


class PayslipSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = Payslip
        fields = "__all__"


class PayslipViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = PayslipSerializer
    permission_classes = [IsInternal]

    def get_queryset(self):
        qs = Payslip.objects.select_related("staff__user").order_by("-year", "-month")
        u = self.request.user
        if u.has_cap("payroll.view") and not self.request.query_params.get("mine"):
            return qs
        return qs.filter(staff__user=u, published_at__isnull=False)


class PayItemViewSet(viewsets.ModelViewSet):
    class _S(serializers.ModelSerializer):
        class Meta:
            model = PayItem
            fields = "__all__"

    serializer_class = _S
    queryset = PayItem.objects.all()

    def get_permissions(self):
        return [HasCap.of("payroll.view" if self.action in ("list", "retrieve") else "payroll.manage")()]
