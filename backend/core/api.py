import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from core import audit, pins
from core.cache import PublicCacheMixin, bump
from core.errors import BusinessError
from core.models import (AuditLog, Closure, DailyPin, Notification, OperatingHours, OtpCode, Outlet, PinRequest,
                         Role, Room, User)
from core.permissions import CAPS, HasCap, IsInternal, ROLE_CAPS, caps_for


def _hash(code, phone):
    return hashlib.sha256(f"{settings.SECRET_KEY}:{phone}:{code}".encode()).hexdigest()


def normalise_phone(p):
    p = "".join(ch for ch in str(p) if ch.isdigit() or ch == "+")
    if p.startswith("0"):
        p = "+60" + p[1:]
    if not p.startswith("+"):
        p = "+" + p
    return p


class OtpThrottle(ScopedRateThrottle):
    scope = "otp"


# ---------------- Auth ----------------
@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def otp_request(request):
    phone = normalise_phone(request.data.get("phone", ""))
    if len(phone) < 9:
        raise BusinessError("bad_phone", "Enter a valid mobile number")
    code = f"{secrets.randbelow(1000000):06d}"
    OtpCode.objects.filter(phone=phone, used=False).update(used=True)
    OtpCode.objects.create(phone=phone, code_hash=_hash(code, phone))
    try:
        from core.tasks import send_sms
        send_sms.delay(phone, f"Séduisant code: {code}. Valid 5 minutes.")
    except Exception:  # never block sign-in on the SMS queue; the code is still valid
        pass
    out = {"sent": True, "phone": phone}
    if settings.SEDUISANT["OTP_DEV_ECHO"]:
        out["dev_code"] = code
    return Response(out)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def otp_verify(request):
    phone = normalise_phone(request.data.get("phone", ""))
    code = str(request.data.get("code", ""))
    otp = OtpCode.objects.filter(phone=phone, used=False,
                                 created_at__gte=timezone.now() - timedelta(minutes=5)).order_by("-id").first()
    if not otp or otp.attempts >= 5:
        raise BusinessError("otp_expired", "Code expired. Request a new one.", 401)
    if otp.code_hash != _hash(code, phone):
        otp.attempts += 1
        otp.save(update_fields=["attempts"])
        raise BusinessError("otp_wrong", "Wrong code", 401)
    user = User.objects.filter(phone=phone).first()
    if user and user.is_internal:
        if user.has_usable_password() and not user.check_password(request.data.get("password", "")):
            raise BusinessError("password_wrong", "Wrong password", 401)
    otp.used = True
    otp.save(update_fields=["used"])
    if user is None:
        from people.models import Client
        user = User.objects.create_user(phone, name=request.data.get("name") or "New client", role=Role.CLIENT)
        Client.objects.create(user=user, code=f"C{secrets.token_hex(3).upper()}")
    if not user.is_active:
        raise BusinessError("inactive", "This account is disabled", 403)
    audit.log("auth.signin", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk)
    refresh = RefreshToken.for_user(user)
    return Response({"access": str(refresh.access_token), "refresh": str(refresh), "user": MeSerializer(user).data})


class MeSerializer(serializers.ModelSerializer):
    caps = serializers.SerializerMethodField()
    outlet_name = serializers.CharField(source="outlet.name", default=None)
    staff_id = serializers.IntegerField(source="staff_profile.id", default=None)
    client_id = serializers.IntegerField(source="client.id", default=None)
    is_beautician = serializers.BooleanField(source="staff_profile.is_beautician", default=False)

    class Meta:
        model = User
        fields = ["id", "name", "phone", "role", "outlet", "outlet_name", "caps", "staff_id", "client_id", "is_beautician"]

    def get_caps(self, u):
        return sorted(caps_for(u))


@api_view(["GET"])
def me(request):
    return Response(MeSerializer(request.user).data)


# ---------------- Outlets ----------------
class HoursSerializer(serializers.ModelSerializer):
    class Meta:
        model = OperatingHours
        exclude = ["outlet"]


class RoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        exclude = ["outlet"]


class ClosureSerializer(serializers.ModelSerializer):
    class Meta:
        model = Closure
        fields = "__all__"


class OutletSerializer(serializers.ModelSerializer):
    hours = HoursSerializer(many=True, read_only=True)
    rooms = RoomSerializer(many=True, read_only=True)

    class Meta:
        model = Outlet
        fields = "__all__"


class OutletPublicSerializer(serializers.ModelSerializer):
    hours = HoursSerializer(many=True, read_only=True)

    class Meta:
        model = Outlet
        fields = ["id", "code", "name", "address", "phone", "latitude", "longitude", "hours"]


class OutletViewSet(PublicCacheMixin, viewsets.ModelViewSet):
    cache_ns = "outlets"

    def get_queryset(self):
        qs = Outlet.objects.prefetch_related("hours", "rooms")
        u = self.request.user
        if not u.is_authenticated or u.role == Role.CLIENT:
            return qs.filter(is_active=True, visible_in_app=True)
        if u.has_cap("outlets.manage") or u.has_cap("bookings.all"):
            return qs
        return qs.filter(pk=u.outlet_id)

    def get_serializer_class(self):
        u = self.request.user
        return OutletSerializer if u.is_authenticated and u.is_internal else OutletPublicSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        return [HasCap.of("outlets.manage")()]

    @action(detail=True, methods=["put"], url_path="hours")
    def set_hours(self, request, pk=None):
        outlet = self.get_object()
        for row in request.data:
            OperatingHours.objects.update_or_create(outlet=outlet, weekday=row["weekday"], defaults={
                k: row.get(k) for k in ("is_open", "opens", "closes", "break_start", "break_end",
                                        "last_booking_minutes_before_close") if k in row})
        audit.log("outlet.hours", outlet=outlet, entity="Outlet", entity_id=outlet.pk, after=request.data)
        bump("outlets")
        from bookings.services import bump_availability
        bump_availability()
        return Response(OutletSerializer(outlet).data)


# ---------------- Users & roles ----------------
class UserSerializer(serializers.ModelSerializer):
    caps = serializers.SerializerMethodField()
    is_beautician = serializers.BooleanField(source="staff_profile.is_beautician", required=False)
    password = serializers.CharField(write_only=True, required=False, min_length=8)

    class Meta:
        model = User
        fields = ["id", "name", "phone", "email", "staff_code", "role", "outlet", "is_active", "extra_caps",
                  "revoked_caps", "caps", "is_beautician", "password"]

    def get_caps(self, u):
        return sorted(caps_for(u))

    def validate_extra_caps(self, v):
        unknown = set(v) - set(CAPS)
        if unknown:
            raise serializers.ValidationError(f"Unknown: {', '.join(unknown)}")
        req = self.context["request"]
        if {"payroll.view", "payroll.manage"} & set(v) and req.user.role != Role.OWNER:
            raise serializers.ValidationError("Only the Owner can grant payroll access")
        return v

    def validate(self, data):
        if data.get("role") == Role.ACCOUNTS and {"payroll.view", "payroll.manage"} & set(data.get("extra_caps", [])):
            raise serializers.ValidationError("Accounts can never be given salary or payroll access")
        if data.get("role") == Role.OWNER and self.context["request"].user.role != Role.OWNER:
            raise serializers.ValidationError("Only the Owner can create another Owner")
        return data

    def create(self, data):
        from people.models import StaffProfile
        beautician = data.pop("staff_profile", {}).get("is_beautician", data.get("role") == Role.STAFF)
        data["phone"] = normalise_phone(data["phone"])
        password = data.pop("password", None)
        user = User.objects.create_user(data.pop("phone"), password, **data)
        if user.role != Role.CLIENT:
            StaffProfile.objects.create(user=user, is_beautician=beautician)
        audit.log("user.create", entity="User", entity_id=user.pk, after={"role": user.role, "outlet": user.outlet_id})
        return user

    def update(self, user, data):
        sp = data.pop("staff_profile", None)
        if data.get("password"):
            user.set_password(data.pop("password"))
        before = {"role": user.role, "outlet": user.outlet_id, "extra": user.extra_caps, "active": user.is_active}
        user = super().update(user, data)
        if sp is not None and hasattr(user, "staff_profile"):
            user.staff_profile.is_beautician = sp.get("is_beautician", user.staff_profile.is_beautician)
            user.staff_profile.save(update_fields=["is_beautician"])
        audit.log("user.update", entity="User", entity_id=user.pk, before=before,
                  after={"role": user.role, "outlet": user.outlet_id, "extra": user.extra_caps, "active": user.is_active})
        return user


class UserViewSet(viewsets.ModelViewSet):
    serializer_class = UserSerializer
    permission_classes = [HasCap.of("users.manage")]
    filterset_fields = ["role", "outlet", "is_active"]
    http_method_names = ["get", "post", "patch"]

    def get_queryset(self):
        return User.objects.exclude(role=Role.CLIENT).select_related("staff_profile", "outlet").order_by("name")

    @action(detail=False, methods=["get"])
    def roles(self, request):
        return Response({"roles": [{"value": r.value, "label": r.label, "caps": sorted(ROLE_CAPS[r])}
                                   for r in Role if r != Role.CLIENT], "caps": CAPS})


# ---------------- Daily PIN ----------------
@api_view(["GET"])
@permission_classes([HasCap.of("pins.hold")])
def pins_today(request):
    out = []
    today = timezone.localdate()
    for o in Outlet.objects.filter(is_active=True):
        p = pins.ensure_pin(o)
        out.append({"outlet": o.pk, "outlet_name": o.name, "date": today, "uses": p.uses})
    return Response(out)


@api_view(["POST"])
@permission_classes([HasCap.of("pins.hold")])
def pin_reveal(request, outlet_id):
    o = Outlet.objects.get(pk=outlet_id)
    return Response({"outlet": o.pk, "pin": pins.reveal(o, request.user)})


@api_view(["POST"])
@permission_classes([HasCap.of("pins.hold")])
def pin_regenerate(request, outlet_id):
    o = Outlet.objects.get(pk=outlet_id)
    pins.regenerate(o, request.user)
    return Response({"ok": True})


class PinRequestSerializer(serializers.ModelSerializer):
    requested_by_name = serializers.CharField(source="requested_by.name", read_only=True)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True)

    class Meta:
        model = PinRequest
        fields = ["id", "outlet", "outlet_name", "requested_by", "requested_by_name", "reason", "status", "created_at",
                  "decided_at"]
        read_only_fields = ["outlet", "requested_by", "status", "decided_at"]


class PinRequestViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = PinRequestSerializer
    permission_classes = [HasCap.of("pins.hold", "pins.request")]

    def get_queryset(self):
        qs = PinRequest.objects.select_related("requested_by", "outlet")
        u = self.request.user
        return qs if u.has_cap("pins.hold") else qs.filter(requested_by=u)

    def create(self, request, *args, **kwargs):
        req = pins.request_pin(request.user, request.data.get("reason", ""))
        return Response(PinRequestSerializer(req).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        req = pins.decide_request(self.get_object(), request.user, bool(request.data.get("approve")))
        return Response(PinRequestSerializer(req).data)


# ---------------- Notifications ----------------
class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        exclude = ["user"]


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)

    @action(detail=False, methods=["post"])
    def read_all(self, request):
        self.get_queryset().filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response({"ok": True})


# ---------------- Audit ----------------
class AuditSerializer(serializers.ModelSerializer):
    actor_name = serializers.CharField(source="actor.name", default=None)
    outlet_name = serializers.CharField(source="outlet.name", default=None)

    class Meta:
        model = AuditLog
        fields = ["id", "at", "actor", "actor_name", "actor_role", "outlet", "outlet_name", "action", "entity",
                  "entity_id", "before", "after", "ip", "device", "pin_used"]


class AuditViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditSerializer
    permission_classes = [HasCap.of("audit.all", "audit.outlet")]
    filterset_fields = ["action", "outlet", "actor", "pin_used", "entity"]

    def get_queryset(self):
        qs = AuditLog.objects.select_related("actor", "outlet")
        u = self.request.user
        if not u.has_cap("audit.all"):
            qs = qs.filter(outlet_id=u.outlet_id)
        # Payroll actions are only visible to payroll holders.
        if not u.has_cap("payroll.view"):
            qs = qs.exclude(action__startswith="payroll.").exclude(action__startswith="salary.")
        return qs


# ---------------- Dashboard ----------------
@api_view(["GET"])
@permission_classes([IsInternal])
def dashboard(request):
    from bookings.models import Appointment
    from sales.models import Invoice
    u = request.user
    scope = None if (u.has_cap("reports.group") or u.has_cap("bookings.all")) else u.outlet_id
    key = f"dash:{scope}:{timezone.localdate()}"
    data = cache.get(key)
    if data is None:
        today = timezone.localdate()
        inv = Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__date=today)
        ap = Appointment.objects.filter(start__date=today)
        unpaid = Appointment.objects.filter(status=Appointment.Status.AWAITING_PAYMENT)
        flagged = Appointment.objects.filter(status=Appointment.Status.FLAGGED)
        if scope:
            inv, ap, unpaid, flagged = (q.filter(outlet_id=scope) for q in (inv, ap, unpaid, flagged))
        by_outlet = (Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__date__gte=today.replace(day=1))
                     .values("outlet__name").annotate(total=Sum("total"), refunded=Sum("refunded")).order_by("-total"))
        if scope:
            by_outlet = by_outlet.filter(outlet_id=scope)
        data = {
            "sales_today": inv.aggregate(s=Sum("total"))["s"] or 0,
            "appointments_today": ap.exclude(status__in=[Appointment.Status.CANCELLED, Appointment.Status.RELEASED]).count(),
            "awaiting_payment": unpaid.count(),
            "awaiting_payment_amount": unpaid.aggregate(s=Sum("amount_due"))["s"] or 0,
            "flagged_treatments": flagged.count(),
            "pending_pin_requests": PinRequest.objects.filter(status="PENDING").count() if u.has_cap("pins.hold") else None,
            "status_today": list(ap.values("status").annotate(n=Count("id"))),
            "sales_by_outlet_month": [{"outlet": r["outlet__name"], "net": (r["total"] or 0) - (r["refunded"] or 0)}
                                      for r in by_outlet],
        }
        cache.set(key, data, 30)
    return Response(data)


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    from django.db import connection
    with connection.cursor() as c:
        c.execute("SELECT 1")
    return Response({"ok": True})


@api_view(["GET"])
@permission_classes([HasCap.of("reports.group", "reports.outlet")])
def sales_report(request):
    """Sales only. Deliberately contains no salary, commission or payout figures (safe for Accounts)."""
    from datetime import date

    from sales.models import Invoice, InvoiceLine
    u = request.user
    d_from = date.fromisoformat(request.query_params.get("from"))
    d_to = date.fromisoformat(request.query_params.get("to"))
    inv = Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__date__gte=d_from, paid_at__date__lte=d_to)
    if not u.has_cap("reports.group"):
        inv = inv.filter(outlet_id=u.outlet_id)
    agg = inv.aggregate(g=Sum("total"), r=Sum("refunded"))
    gross, refunded = agg["g"] or 0, agg["r"] or 0
    app = inv.filter(channel=Invoice.Channel.APP).aggregate(s=Sum("total"))["s"] or 0
    by_outlet = inv.values("outlet__name").annotate(a=Sum("total"), r=Sum("refunded")).order_by("-a")
    lines = InvoiceLine.objects.filter(invoice__in=inv)
    items = {}
    for l in lines.select_related("service", "package", "product").only("qty", "unit_price", "refunded", "service__name",
                                                                         "package__name", "product__name"):
        k = l.item.name
        q, a = items.get(k, (0, 0))
        items[k] = (q + l.qty, a + l.unit_price * l.qty - l.refunded)
    top = sorted(items.items(), key=lambda kv: kv[1][1], reverse=True)[:15]
    return Response({
        "gross": str(gross), "refunded": str(refunded), "net": str(gross - refunded),
        "app_share": round(float(app) * 100 / float(gross)) if gross else 0,
        "by_outlet": [{"name": r["outlet__name"], "amount": str((r["a"] or 0) - (r["r"] or 0))} for r in by_outlet],
        "by_item": [{"name": k, "qty": q, "amount": str(a)} for k, (q, a) in top],
    })
