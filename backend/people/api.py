from django.db import transaction
from django.db.models import Q
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from core import audit
from core.errors import BusinessError
from bookings.services import bump_availability
from core.models import Outlet, Role
from core.permissions import HasCap, IsClient, IsInternal
from people.models import Assignment, Client, CommissionGroup, PackageBalance, Shift, StaffProfile


class StaffSerializer(serializers.ModelSerializer):
    """Never contains salary or commission amounts."""

    name = serializers.CharField(source="user.name", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)
    outlet = serializers.IntegerField(source="user.outlet_id", read_only=True)
    outlet_name = serializers.CharField(source="user.outlet.name", read_only=True, default=None)
    group_name = serializers.CharField(source="commission_group.name", read_only=True, default=None)

    class Meta:
        model = StaffProfile
        fields = ["id", "name", "role", "outlet", "outlet_name", "position", "is_beautician", "commission_group",
                  "group_name", "team_leader", "is_team_leader", "tl_override_enabled", "tl_override_rate",
                  "qualified_services", "joined", "rating"]

    def to_representation(self, sp):
        data = super().to_representation(sp)
        req = self.context.get("request")
        # Commission set-up (groups, team-leader override) is for HQ only, not for colleagues.
        if req is not None and not req.user.has_cap("commission.rules"):
            for k in ("commission_group", "group_name", "tl_override_enabled", "tl_override_rate"):
                data.pop(k, None)
        return data


class StaffViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = StaffSerializer
    permission_classes = [IsInternal]
    filterset_fields = ["is_beautician", "commission_group"]
    http_method_names = ["get", "patch"]

    def get_queryset(self):
        qs = StaffProfile.objects.select_related("user", "user__outlet", "commission_group").prefetch_related(
            "qualified_services").filter(user__is_active=True)
        outlet = self.request.query_params.get("outlet")
        if outlet:
            qs = qs.filter(user__outlet_id=outlet)
        return qs.order_by("user__name")

    def partial_update(self, request, *args, **kwargs):
        request.user.require("staff.manage")
        if {"tl_override_rate", "tl_override_enabled", "commission_group"} & set(request.data) and \
                not request.user.has_cap("commission.rules"):
            raise BusinessError("forbidden", "Commission settings need commission.rules", 403)
        return super().partial_update(request, *args, **kwargs)


class ClientSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="user.name")
    phone = serializers.SerializerMethodField()
    consultant_name = serializers.CharField(source="consultant.user.name", default=None, read_only=True)
    relationship = serializers.SerializerMethodField()
    has_app_login = serializers.SerializerMethodField()
    has_password = serializers.SerializerMethodField()
    products_owed = serializers.SerializerMethodField()

    class Meta:
        model = Client
        fields = ["id", "code", "name", "phone", "has_app_login", "has_password", "tier", "home_outlet", "consultant", "consultant_name",
                  "wallet_balance", "points", "skin_notes", "marketing_consent", "relationship", "membership_no",
                  "date_of_birth", "source", "first_visit", "legacy_consultant", "outstanding", "products_owed"]
        read_only_fields = ["wallet_balance", "points", "outstanding", "legacy_consultant", "membership_no"]

    def get_phone(self, c):
        u = self.context["request"].user
        p = c.contact_phone if c.user.phone.startswith("~") else c.user.phone
        if not p or u.has_cap("bookings.outlet") or u.has_cap("bookings.all") or u.role == Role.CLIENT:
            return p
        return p[:4] + "•••" + p[-4:]

    def get_has_app_login(self, c):
        return not c.user.phone.startswith("~")

    def get_has_password(self, c):
        return c.user.has_usable_password()

    def get_products_owed(self, c):
        if self.context.get("view") and getattr(self.context["view"], "action", "") == "list":
            return sum(o.quantity for o in c.products_owed.all() if o.status == "ACTIVE")
        from sales.api import OwedSerializer
        return OwedSerializer(c.products_owed.filter(status="ACTIVE").select_related("product", "outlet")
                              .order_by("sold_at"), many=True).data

    def get_relationship(self, c):
        sp = getattr(self.context["request"].user, "staff_profile", None)
        if not sp:
            return None
        return "assigned" if c.consultant_id == sp.pk else "serviced"


class ClientViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = ClientSerializer
    permission_classes = [IsInternal]
    http_method_names = ["get", "patch", "post"]

    def get_queryset(self):
        u = self.request.user
        qs = Client.objects.select_related("user", "consultant__user").prefetch_related("products_owed")
        if u.has_cap("bookings.all") or u.has_cap("reports.group"):
            pass
        elif u.has_cap("bookings.outlet"):
            qs = qs.filter(Q(home_outlet_id=u.outlet_id) | Q(appointments__outlet_id=u.outlet_id)).distinct()
        else:
            sp = u.staff_profile
            qs = qs.filter(Q(consultant=sp) | Q(appointments__therapist=sp) | Q(appointments__performer=sp)).distinct()
        rel = self.request.query_params.get("relationship")
        if rel == "assigned":
            qs = qs.filter(consultant=getattr(u, "staff_profile", None))
        elif rel == "serviced":
            sp = getattr(u, "staff_profile", None)
            qs = qs.filter(Q(appointments__performer=sp) | Q(appointments__therapist=sp)).exclude(consultant=sp).distinct()
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(user__name__icontains=q) | Q(user__phone__icontains=q) | Q(contact_phone__icontains=q)
                           | Q(code__iexact=q) | Q(membership_no__iexact=q))
        if self.request.query_params.get("has") == "owed":
            qs = qs.filter(products_owed__status="ACTIVE").distinct()
        elif self.request.query_params.get("has") == "outstanding":
            qs = qs.filter(outstanding__gt=0)
        return qs.order_by("user__name")

    def partial_update(self, request, *args, **kwargs):
        if not (request.user.has_cap("bookings.outlet") or request.user.has_cap("bookings.all")):
            raise BusinessError("forbidden", "Read only", 403)
        return super().partial_update(request, *args, **kwargs)

    @action(detail=True, methods=["get"])
    def packages(self, request, pk=None):
        return Response(PackageBalanceSerializer(self.get_object().packages.select_related("service"), many=True).data)

    @action(detail=True, methods=["post"], url_path="set-password",
            permission_classes=[HasCap.of("bookings.outlet", "bookings.all")])
    def set_password(self, request, pk=None):
        """Front desk gives a member a temporary password (shown once); she must change it at first sign-in."""
        import secrets as _s
        c = self.get_object()
        u = c.user
        if u.phone.startswith("~"):
            raise BusinessError("no_login", "This client shares a phone number with another client. Give her her own "
                                            "mobile number first (Users & roles), then set the password.")
        alphabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
        temp = "".join(_s.choice(alphabet) for _ in range(8))
        u.set_password(temp)
        u.must_change_password = True
        u.failed_logins, u.locked_until = 0, None
        u.save(update_fields=["password", "must_change_password", "failed_logins", "locked_until"])
        audit.log("member.password_reset", actor=request.user, entity="Client", entity_id=c.pk, after={"client": c.code})
        return Response({"phone": u.phone, "temporary_password": temp})

    @action(detail=True, methods=["post"], url_path=r"packages/(?P<bal_id>\d+)/adjust",
            permission_classes=[HasCap.of("pricing.approve")])
    def adjust_package(self, request, pk=None, bal_id=None):
        """Management adds or removes sessions, e.g. releasing a migrated package once the client has paid."""
        from people.models import SessionLedger
        try:
            delta = int(request.data.get("sessions"))
        except (TypeError, ValueError):
            raise BusinessError("bad_sessions", "Enter how many sessions to add (or a negative number to remove).")
        reason = (request.data.get("reason") or "").strip()
        if not delta or not reason:
            raise BusinessError("bad_sessions", "Enter the number of sessions and a reason.")
        with transaction.atomic():
            bal = PackageBalance.objects.select_for_update().get(pk=bal_id, client=self.get_object())
            if bal.sessions_left + delta < 0:
                raise BusinessError("bad_sessions", f"Only {bal.sessions_left} sessions left to remove.")
            before = {"sessions_left": bal.sessions_left, "sessions_total": bal.sessions_total}
            bal.sessions_left += delta
            bal.sessions_total = max(bal.sessions_total + max(delta, 0), bal.sessions_left)
            bal.save(update_fields=["sessions_left", "sessions_total"])
            SessionLedger.objects.create(balance=bal, delta=delta, kind=SessionLedger.Kind.ADJUST, by=request.user)
            audit.log("package.adjust", actor=request.user, entity="PackageBalance", entity_id=bal.pk, before=before,
                      after={"sessions_left": bal.sessions_left, "sessions_total": bal.sessions_total,
                             "reason": reason[:200], "client": bal.client.code, "service": bal.service.sku})
        return Response(PackageBalanceSerializer(bal).data)


class PackageBalanceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)

    class Meta:
        model = PackageBalance
        fields = ["id", "service", "service_name", "package", "sessions_total", "sessions_left", "expires", "source",
                  "value", "client_owing", "reference", "note", "sold_at"]


class ShiftSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = Shift
        fields = "__all__"


class ShiftViewSet(viewsets.ModelViewSet):
    serializer_class = ShiftSerializer
    permission_classes = [IsInternal]
    filterset_fields = {"outlet": ["exact"], "staff": ["exact"], "date": ["gte", "lte", "exact"]}

    def get_queryset(self):
        u = self.request.user
        qs = Shift.objects.select_related("staff__user")
        if u.has_cap("staff.manage"):
            return qs
        if u.has_cap("staff.outlet"):
            return qs.filter(outlet_id=u.outlet_id)
        return qs.filter(staff__user=u, published=True)

    def perform_create(self, ser):
        self._check(ser.validated_data.get("outlet"))
        s = ser.save()
        transaction.on_commit(bump_availability)
        audit.log("roster.set", outlet=s.outlet_id, entity="Shift", entity_id=s.pk, after=ser.data)

    def perform_update(self, ser):
        self._check(ser.validated_data.get("outlet", ser.instance.outlet))
        before = ShiftSerializer(ser.instance).data
        s = ser.save()
        transaction.on_commit(bump_availability)
        audit.log("roster.change", outlet=s.outlet_id, entity="Shift", entity_id=s.pk, before=before, after=ser.data)

    @action(detail=False, methods=["post"], url_path="copy-week")
    def copy_week(self, request):
        """Copy one week's roster (Mon–Sun) to another week for an outlet. Leave and existing shifts are kept."""
        from datetime import date as _d, timedelta as _td
        outlet = Outlet.objects.get(pk=request.data["outlet"])
        self._check(outlet)
        src, dst = _d.fromisoformat(request.data["from"]), _d.fromisoformat(request.data["to"])
        made = 0
        for sh in Shift.objects.filter(outlet=outlet, date__gte=src, date__lt=src + _td(days=7)).exclude(kind=Shift.Kind.LEAVE):
            day = dst + (sh.date - src)
            if Shift.objects.filter(staff=sh.staff, date=day).exists():
                continue
            Shift.objects.create(staff=sh.staff, outlet=outlet, date=day, kind=sh.kind, start=sh.start, end=sh.end,
                                 published=True)
            made += 1
        transaction.on_commit(bump_availability)
        audit.log("roster.copy_week", outlet=outlet, entity="Shift", after={"from": src, "to": dst, "created": made})
        return Response({"created": made})

    def perform_destroy(self, instance):
        self._check(instance.outlet)
        audit.log("roster.delete", outlet=instance.outlet_id, entity="Shift", entity_id=instance.pk,
                  before=ShiftSerializer(instance).data)
        instance.delete()
        transaction.on_commit(bump_availability)

    def _check(self, outlet):
        u = self.request.user
        if not (u.has_cap("staff.manage") or (u.has_cap("staff.outlet") and outlet and outlet.pk == u.outlet_id)):
            raise BusinessError("forbidden", "You can only edit your own outlet's roster", 403)


class AssignmentSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = Assignment
        fields = "__all__"
        read_only_fields = ["created_by"]


class AssignmentViewSet(viewsets.ModelViewSet):
    """Permanent transfer, temporary job or stand-in cover."""

    serializer_class = AssignmentSerializer
    permission_classes = [HasCap.of("staff.manage")]
    queryset = Assignment.objects.select_related("staff__user").order_by("-starts")

    def perform_create(self, ser):
        a = ser.save(created_by=self.request.user)
        if a.kind == Assignment.Kind.PERMANENT:
            a.staff.user.outlet_id = a.outlet_id
            a.staff.user.save(update_fields=["outlet"])
        audit.log("staff.assign", outlet=a.outlet_id, entity="Assignment", entity_id=a.pk,
                  after={"kind": a.kind, "staff": a.staff_id, "from": str(a.starts), "to": str(a.ends)})


class CommissionGroupViewSet(viewsets.ModelViewSet):
    queryset = CommissionGroup.objects.all()
    permission_classes = [HasCap.of("commission.rules", "staff.manage")]

    class _S(serializers.ModelSerializer):
        class Meta:
            model = CommissionGroup
            fields = "__all__"

    serializer_class = _S


@api_view(["GET"])
@permission_classes([IsClient])
def my_profile(request):
    """Client's own wallet, points and package balances."""
    c = request.user.client
    pkgs = c.packages.select_related("service").order_by("expires")
    owed = c.products_owed.filter(status="ACTIVE").select_related("product", "outlet").order_by("sold_at")
    return Response({"code": c.code, "tier": c.tier, "wallet_balance": str(c.wallet_balance), "points": c.points,
                     "outstanding": str(c.outstanding),
                     "packages": PackageBalanceSerializer(pkgs, many=True).data,
                     "products_owed": [{"id": o.id, "product": o.product.name, "quantity": o.quantity,
                                        "outlet": o.outlet.name, "since": o.sold_at} for o in owed]})
