from decimal import Decimal
from django.utils import timezone

from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from compensation import services
from compensation.models import (CommissionPlan, CommissionRule, ManagerCommission, ManagerCommissionStatement, CommissionStatement, MonthlyTarget, PayItem, Payslip,
                                 SalaryProfile)
from core import audit, conf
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

    def perform_destroy(self, r):
        audit.log("commission.rule.delete", entity="CommissionRule", entity_id=r.pk, before=RuleSerializer(r).data)
        r.delete()


class PlanSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True, default=None)

    class Meta:
        model = CommissionPlan
        fields = ["id", "staff", "staff_name", "active", "rate_below", "rate_achieved", "tiers", "default_target", "sp_below"]

    def validate_tiers(self, v):
        out = []
        for t in v or []:
            try:
                lo = Decimal(str(t.get("from")))
                hi = Decimal(str(t["to"])) if t.get("to") not in (None, "") else None
                r = Decimal(str(t.get("rate")))
            except Exception:
                raise serializers.ValidationError("Each tier needs a from amount, an optional to amount and a rate %")
            if r < 0 or lo < 0 or (hi is not None and hi <= lo):
                raise serializers.ValidationError(f"Tier from {lo}: 'to' must be above 'from' and the rate 0% or more")
            out.append({"from": str(lo), "to": str(hi) if hi is not None else "", "rate": str(r)})
        return sorted(out, key=lambda t: Decimal(t["from"]))


class PlanViewSet(viewsets.ModelViewSet):
    """Sales-target commission (Rate A + Rate B): the standard plan (staff empty) and per-staff plans."""
    serializer_class = PlanSerializer
    permission_classes = [HasCap.of("commission.rules")]
    queryset = CommissionPlan.objects.select_related("staff__user").order_by("staff__user__name")

    def perform_create(self, ser):
        p = ser.save()
        audit.log("commission.plan.create", entity="CommissionPlan", entity_id=p.pk, after=ser.data)

    def perform_update(self, ser):
        before = PlanSerializer(ser.instance).data
        p = ser.save()
        audit.log("commission.plan.update", entity="CommissionPlan", entity_id=p.pk, before=before, after=ser.data)

    def perform_destroy(self, p):
        if p.staff_id is None:
            raise BusinessError("standard_plan", "The standard plan can't be removed; switch it off instead.")
        audit.log("commission.plan.delete", entity="CommissionPlan", entity_id=p.pk, before=PlanSerializer(p).data)
        p.delete()


class ManagerCommissionSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True)

    class Meta:
        model = ManagerCommission
        fields = ["id", "staff", "staff_name", "active", "kind", "outlet", "outlet_name", "target", "rate", "tiers"]

    def validate_tiers(self, v):
        return PlanSerializer().validate_tiers(v)


class ManagerCommissionViewSet(viewsets.ModelViewSet):
    """Each manager's outlet commission settings (rates only; amounts are under payroll)."""
    serializer_class = ManagerCommissionSerializer
    permission_classes = [HasCap.of("commission.rules")]
    queryset = ManagerCommission.objects.select_related("staff__user", "outlet").order_by("staff__user__name")

    def perform_create(self, ser):
        m = ser.save()
        audit.log("commission.manager.create", entity="ManagerCommission", entity_id=m.pk, after=ser.data)

    def perform_update(self, ser):
        before = ManagerCommissionSerializer(ser.instance).data
        m = ser.save()
        audit.log("commission.manager.update", entity="ManagerCommission", entity_id=m.pk, before=before, after=ser.data)

    def perform_destroy(self, m):
        audit.log("commission.manager.delete", entity="ManagerCommission", entity_id=m.pk, before=ManagerCommissionSerializer(m).data)
        m.delete()

    @action(detail=True, methods=["get"], permission_classes=[HasCap.of("payroll.view")])
    def preview(self, request, pk=None):
        """This month so far (or ?year=&month=): outlet sales, her sales, achievement, rate and commission."""
        m = self.get_object()
        now = timezone.localdate()
        y, mo = int(request.query_params.get("year", now.year)), int(request.query_params.get("month", now.month))
        d = services.compute_manager_statement(m.staff, y, mo, save=False) or {}
        return Response({k: (str(v) if v is not None and not hasattr(v, "pk") else (v.name if hasattr(v, "pk") else None))
                         for k, v in d.items()} | {"year": y, "month": mo})


class ManagerStatementSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True)

    class Meta:
        model = ManagerCommissionStatement
        fields = "__all__"


class ManagerStatementViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ManagerStatementSerializer
    permission_classes = [HasCap.of("payroll.view")]
    queryset = ManagerCommissionStatement.objects.select_related("staff__user", "outlet").order_by("-year", "-month")
    filterset_fields = ["year", "month", "staff"]


def _year_month(src):
    now = timezone.localdate()
    try:
        y, m = int(src.get("year") or now.year), int(src.get("month") or now.month)
        assert 1 <= m <= 12 and 2000 <= y <= 2100
    except (ValueError, AssertionError):
        raise BusinessError("bad_month", "Choose a month")
    return y, m


@api_view(["GET"])
@permission_classes([HasCap.of("commission.rules")])
def rates_template(request):
    """Excel workbook with everyone's current rates, manager commission and item rates, ready to edit."""
    from django.http import HttpResponse
    from compensation import rates_excel
    y, m = _year_month(request.query_params)
    audit.log("commission.rates_template", entity="CommissionPlan", after={"month": f"{y}-{m:02d}"})
    resp = HttpResponse(rates_excel.template(y, m),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="Commission_rates_{y}-{m:02d}.xlsx"'
    return resp


@api_view(["POST"])
@permission_classes([HasCap.of("commission.rules")])
def rates_upload(request):
    """{file, year, month, dry_run=1}: check first (every change listed), then save with dry_run=0."""
    from compensation import rates_excel
    f = request.FILES.get("file")
    if not f:
        raise BusinessError("no_file", "Choose the rates file (.xlsx).")
    y, m = _year_month(request.data)
    dry = str(request.data.get("dry_run", "1")).lower() not in ("0", "false", "no")
    return Response(rates_excel.upload(f.read(), y, m, request.user, dry))


@api_view(["POST"])
@permission_classes([HasCap.of("commission.rules", "payroll.view")])
def plan_calculator(request):
    """Try Rate A + Rate B: target 18,000, salon 17,000, own-rate 3,000 at 5% → 850 + 170 + 150 = 1,170."""
    d = request.data
    std = CommissionPlan.objects.filter(staff__isnull=True).first()
    tiers = d.get("tiers") if d.get("tiers") is not None else (std.tiers if std else [])
    salon = Decimal(str(d.get("sales") or 0))                # salon (normal-commission) sales
    own_sales = Decimal(str(d.get("own_sales") or 0))        # items with their own rate that count towards the target
    own = services.money(own_sales * Decimal(str(d.get("own_rate") or 0)) / 100)
    a, b, ok, tr = services.plan_commission(salon + own_sales,
                                            Decimal(str(d["target"])) if d.get("target") not in (None, "") else None,
                                            d.get("rate_below", std.rate_below if std else "2.5"),
                                            d.get("rate_achieved", std.rate_achieved if std else "5"), tiers, salon)
    sp = Decimal(str(d.get("normal_sp") or 0))
    spb = Decimal(str(d.get("sp_below", std.sp_below if std else "2.5")))
    return Response({"rate_a": str(a), "rate_b": str(b), "own": str(own), "total": str(a + b + own), "valid": str(salon + own_sales),
                     "target_achieved": ok, "tier_rate": str(tr),
                     "service_points": str(services.money(sp if ok else sp * spb / 100))})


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
        plan = services.plan_for(sp)
        below = plan.sp_below if plan is not None else conf.get_decimal("SP_BELOW_TARGET_PERCENT")
        data["sp_rate"] = Decimal("100") if data["target_achieved"] else Decimal(str(below))
        t = data.get("target")
        data["achievement"] = (data["monthly_sales"] * 100 / t).quantize(Decimal("0.1")) if t else None
        data["to_target"] = max(t - data["monthly_sales"], Decimal("0")) if t else None
        data["plan"] = plan is not None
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
    staff_code = serializers.CharField(source="staff.user.staff_code", read_only=True)
    outlet = serializers.CharField(source="staff.user.outlet.code", read_only=True, default="")

    id_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    id_number_last4 = serializers.SerializerMethodField()

    class Meta:
        model = SalaryProfile
        exclude = ["id_number_enc"]

    def get_id_number_last4(self, s):
        from compensation.statutory_files import _ident
        num = _ident(s)[1]
        return ("•••• " + num[-4:]) if num else ""

    def validate(self, attrs):
        import re
        raw = attrs.pop("id_number", None)
        kind = attrs.get("id_type") or getattr(self.instance, "id_type", "NRIC")
        if raw is not None:
            num = re.sub(r"[\s-]+", "", raw).upper()
            if num and kind == "NRIC" and not re.fullmatch(r"\d{12}", num):
                raise serializers.ValidationError({"id_number": "A MyKad number has 12 digits"})
            if num and kind == "PASSPORT" and not re.fullmatch(r"[A-Z0-9]{5,12}", num):
                raise serializers.ValidationError({"id_number": "Passport numbers are 5 to 12 letters and digits"})
            from core import crypto
            attrs["id_number_enc"] = crypto.encrypt(num) if num else ""
            self._id_changed = True
        if attrs.get("id_country"):
            attrs["id_country"] = attrs["id_country"].strip().upper()[:2]
        return attrs


class SalaryViewSet(viewsets.ModelViewSet):
    """CONFIDENTIAL salary data."""

    serializer_class = SalarySerializer
    queryset = SalaryProfile.objects.select_related("staff__user")
    http_method_names = ["get", "post", "patch"]

    def get_permissions(self):
        cap = "payroll.view" if self.action in ("list", "retrieve") else "payroll.manage"
        return [HasCap.of(cap)()]

    @action(detail=False, methods=["get"])
    def missing(self, request):
        """Active staff with no salary set up yet."""
        from core.models import Role
        qs = StaffProfile.objects.select_related("user__outlet").filter(user__is_active=True, salary__isnull=True) \
            .exclude(user__role__in=[Role.CLIENT, Role.OWNER]).order_by("user__name")
        return Response([{"id": sp.pk, "name": sp.user.name, "staff_code": sp.user.staff_code,
                          "outlet": getattr(sp.user.outlet, "code", "")} for sp in qs])

    def perform_create(self, ser):
        s = ser.save()
        audit.log("salary.set", entity="SalaryProfile", entity_id=s.pk, outlet=s.staff.user.outlet_id,
                  after={"staff": s.staff.user.name})

    def perform_update(self, ser):
        fields = ("basic_salary", "fixed_allowance", "effective_from", "residency", "date_of_birth", "pcb_monthly",
                  "socso_first_insured_55_plus", "skbbk_opted_out", "eis_exempt", "epf_no", "socso_no", "tax_no")
        fields += ("id_type", "id_country")
        before = {f: getattr(ser.instance, f, None) for f in fields}
        s = ser.save()
        after = {f: getattr(s, f, None) for f in fields}
        if getattr(ser, "_id_changed", False):
            after["id_number"] = "changed"            # never the number itself
        audit.log("salary.change", entity="SalaryProfile", entity_id=s.pk, outlet=s.staff.user.outlet_id,
                  before={"staff": s.staff.user.name, **before}, after=after)


class PayslipSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    staff_code = serializers.CharField(source="staff.user.staff_code", read_only=True)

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

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        from django.http import HttpResponse
        from compensation.payslip_pdf import render
        p = self.get_object()
        audit.log("payslip.pdf_download", entity="Payslip", entity_id=p.pk, after={"staff": p.staff.user.name,
                                                                                 "month": f"{p.year}-{p.month:02d}"})
        resp = HttpResponse(render(p, _pdf_lang(request)), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="Payslip_{p.year}-{p.month:02d}_{p.staff.user.staff_code or p.pk}.pdf"'
        return resp


class PayItemViewSet(viewsets.ModelViewSet):
    class _S(serializers.ModelSerializer):
        class Meta:
            model = PayItem
            fields = "__all__"

    serializer_class = _S
    queryset = PayItem.objects.select_related("staff__user").order_by("-year", "-month", "staff__user__name")
    filterset_fields = ["year", "month", "staff"]

    def get_permissions(self):
        return [HasCap.of("payroll.view" if self.action in ("list", "retrieve") else "payroll.manage")()]

    def _check_open(self, staff, year, month):
        if Payslip.objects.filter(staff=staff, year=year, month=month, published_at__isnull=False).exists():
            raise BusinessError("published", "That month's payslip is already published. Add it to next month.")

    def perform_create(self, ser):
        d = ser.validated_data
        self._check_open(d["staff"], d["year"], d["month"])
        it = ser.save(created_by=self.request.user)
        audit.log("payitem.add", entity="PayItem", entity_id=it.pk, outlet=it.staff.user.outlet_id,
                  after={"staff": it.staff.user.name, "kind": it.kind, "label": it.label, "amount": str(it.amount),
                         "month": f"{it.year}-{it.month:02d}"})

    def perform_destroy(self, it):
        self._check_open(it.staff, it.year, it.month)
        audit.log("payitem.remove", entity="PayItem", entity_id=it.pk, outlet=it.staff.user.outlet_id,
                  before={"staff": it.staff.user.name, "kind": it.kind, "label": it.label, "amount": str(it.amount)})
        it.delete()


def _ym(request):
    try:
        y, m = int(request.data.get("year") or request.query_params.get("year")), \
            int(request.data.get("month") or request.query_params.get("month"))
        assert 1 <= m <= 12 and 2020 <= y <= 2100
        return y, m
    except (TypeError, ValueError, AssertionError):
        raise BusinessError("bad_month", "Choose the month and year.")


@api_view(["POST"])
@permission_classes([HasCap.of("payroll.manage")])
def payroll_run(request):
    """Create / refresh this month's draft payslips (EPF, SOCSO, EIS, PCB worked out)."""
    from compensation import payroll
    y, m = _ym(request)
    made = payroll.run(y, m, request.user)
    return Response({"payslips": made, **payroll.summary(y, m)})


@api_view(["POST"])
@permission_classes([HasCap.of("payroll.manage")])
def payroll_publish(request):
    from compensation import payroll
    y, m = _ym(request)
    return Response({"published": payroll.publish(y, m, request.user)})


@api_view(["POST"])
@permission_classes([HasCap.of("payroll.manage")])
def payroll_mark_paid(request):
    """{year, month, ids?, method: BANK|CASH|CHEQUE, ref?, paid_on?: YYYY-MM-DD, undo?: true}"""
    from datetime import date as _date
    from compensation import payroll
    y, m = _ym(request)
    d = request.data
    try:
        day = _date.fromisoformat(d["paid_on"]) if d.get("paid_on") else None
    except ValueError:
        raise BusinessError("bad_date", "Paid on must be a date")
    n = payroll.mark_paid(y, m, request.user, ids=[int(i) for i in (d.get("ids") or [])] or None,
                          method=str(d.get("method") or "BANK").upper(), ref=d.get("ref", ""), paid_on=day,
                          undo=str(d.get("undo")).lower() in ("1", "true"))
    return Response({"payslips": n, **payroll.summary(y, m)})


@api_view(["GET"])
@permission_classes([HasCap.of("payroll.view")])
def payroll_summary(request):
    """Totals to pay EPF, PERKESO, LHDN and staff. ?format=csv for a spreadsheet."""
    from compensation import payroll
    y, m = _ym(request)
    data = payroll.summary(y, m)
    if request.query_params.get("export") == "csv":
        import csv
        import io
        from django.http import HttpResponse
        buf = io.StringIO()
        w = csv.writer(buf)
        if request.query_params.get("list") == "payment":     # who to pay and how much (bank: last 4 digits only)
            cols = ["staff_code", "name", "bank", "account_last4", "net", "paid", "paid_on", "paid_method", "paid_ref"]
            w.writerow(cols)
            for r in data["rows"]:
                w.writerow([("Yes" if r[c] else "No") if c == "paid" else r.get(c, "") for c in cols])
            w.writerow(["", "TOTAL", "", "", data["totals"]["net"]])
            audit.log("payroll.export", entity="Payroll", entity_id=f"{y}-{m:02d}", after={"list": "payment"})
            resp = HttpResponse("\ufeff" + buf.getvalue(), content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="Salary_payments_{y}-{m:02d}.csv"'
            return resp
        cols = ["staff_code", "name", "gross", "epf_employee", "epf_employer", "socso_employee", "skbbk_employee",
                "socso_employer", "eis_employee", "eis_employer", "pcb", "hrd_levy", "deductions", "net",
                "employer_cost"]
        w.writerow(cols)
        for r in data["rows"]:
            w.writerow([r.get(c, "") for c in cols])
        w.writerow(["", "TOTAL"] + [data["totals"].get(c, "") for c in cols[2:]])
        audit.log("payroll.export", entity="Payroll", entity_id=f"{y}-{m:02d}")
        resp = HttpResponse("\ufeff" + buf.getvalue(), content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="Payroll_{y}-{m:02d}.csv"'
        return resp
    return Response(data)


@api_view(["GET", "PUT"])
@permission_classes([HasCap.of("payroll.view")])
def payroll_employer(request):
    """Company details printed on the EPF / PERKESO / LHDN files. PUT: payroll managers."""
    from core.models import SystemSetting
    from compensation import statutory_files as F
    if request.method == "PUT":
        if not request.user.has_cap("payroll.manage"):
            raise BusinessError("forbidden", "Only payroll managers can change these", 403)
        before = F.employer()
        new = {k: str(request.data.get(k, before[k]) or "").strip()[:80] for k in F.EMPLOYER_FIELDS}
        SystemSetting.objects.update_or_create(key="PAYROLL_EMPLOYER", defaults={"value": new})
        audit.log("payroll.employer", actor=request.user, entity="SystemSetting", entity_id="PAYROLL_EMPLOYER",
                  before=before, after=new)
    return Response({"values": F.employer(), "labels": F.EMPLOYER_FIELDS})


@api_view(["GET"])
@permission_classes([HasCap.of("payroll.manage")])
def payroll_files(request, kind=None):
    """?year&month: what's ready / missing. /payroll/files/<epf|perkeso|pcb>?year&month downloads that file."""
    from django.http import HttpResponse
    from compensation import statutory_files as F
    y, m = _ym(request)
    if kind is None:
        return Response(F.readiness(y, m))
    if kind not in F.FILES:
        raise BusinessError("not_found", "Unknown file", 404)
    try:
        f = F.FILES[kind](y, m)
    except F.Problems as e:
        raise BusinessError("file_problems", "Fix these first: " + " · ".join(e.problems[:8]),
                            extra={"problems": e.problems})
    audit.log("payroll.statutory_file", actor=request.user, entity="Payroll", entity_id=f"{y}-{m:02d}",
              after={"file": kind, "name": f["name"], "people": f["count"]})
    resp = HttpResponse(f["content"].encode("ascii", "replace"), content_type="text/plain; charset=us-ascii")
    resp["Content-Disposition"] = f'attachment; filename="{f["name"]}"'
    resp["Cache-Control"] = "no-store"
    return resp


def _pdf_lang(request):
    """?lang=en|zh, else the viewer's own language (EN | 中文 switch)."""
    lang = str(request.query_params.get("lang") or getattr(request.user, "language", "en") or "en").lower()
    return lang if lang in ("en", "zh") else "en"
