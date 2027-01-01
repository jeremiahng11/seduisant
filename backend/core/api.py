import json
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from core import audit, currency, mfa, pins
from core.notify import notify
from core.cache import PublicCacheMixin, bump
from core.errors import BusinessError
from core.models import (AccessGroup, AuditLog, PhoneHistory, Closure, DailyPin, Notification, OperatingHours, OtpCode, Outlet, PinRequest,
                         Role, Room, SystemSetting, User)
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
    """Step 1. Clients always get an SMS code. Staff console: tells the page which second factor to ask for."""
    phone = normalise_phone(request.data.get("phone", ""))
    if len(phone) < 9:
        raise BusinessError("bad_phone", "Enter a valid mobile number")
    if request.data.get("console"):
        user = User.objects.filter(phone=phone, is_active=True).first()
        if user and user.is_internal and user.mfa_enabled:
            return Response({"sent": False, "phone": phone, "method": "totp"})
        if not mfa.sms_available():
            # No SMS gateway yet: password only, then the authenticator is set up straight away.
            return Response({"sent": False, "phone": phone, "method": "password"})
    code = f"{secrets.randbelow(1000000):06d}"
    OtpCode.objects.filter(phone=phone, used=False).update(used=True)
    OtpCode.objects.create(phone=phone, code_hash=_hash(code, phone))
    try:
        from core.tasks import send_sms
        send_sms.delay(phone, f"Séduisant code: {code}. Valid 5 minutes.")
    except Exception:  # never block sign-in on the SMS queue; the code is still valid
        pass
    out = {"sent": True, "phone": phone, "method": "sms"}
    if settings.SEDUISANT["OTP_DEV_ECHO"]:
        out["dev_code"] = code
    return Response(out)


def _check_sms_code(phone, code):
    otp = OtpCode.objects.filter(phone=phone, used=False,
                                 created_at__gte=timezone.now() - timedelta(minutes=5)).order_by("-id").first()
    if not otp or otp.attempts >= 5:
        raise BusinessError("otp_expired", "Code expired. Request a new one.", 401)
    if otp.code_hash != _hash(code, phone):
        otp.attempts += 1
        otp.save(update_fields=["attempts"])
        raise BusinessError("otp_wrong", "Wrong code", 401)
    otp.used = True
    otp.save(update_fields=["used"])


def _tokens(user):
    audit.log("auth.signin", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk,
              after={"mfa": user.mfa_enabled})
    from core.sessions import issue
    refresh = issue(user)
    return Response({"access": str(refresh.access_token), "refresh": str(refresh), "user": MeSerializer(user).data})


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def otp_verify(request):
    """Step 2. Clients: SMS code. Staff: password + authenticator code (or SMS / set-up on first sign-in)."""
    phone = normalise_phone(request.data.get("phone", ""))
    code = str(request.data.get("code", ""))
    console = bool(request.data.get("console"))
    user = User.objects.filter(phone=phone).first()

    if console:
        if user is None or not user.is_internal:
            # Never create accounts from the staff console; same answer whether or not the number exists.
            raise BusinessError("no_staff_account", "No staff account uses this number. Ask HQ to add you in Users & roles.", 403)
        if not user.is_active:
            raise BusinessError("inactive", "This account is disabled", 403)
        now = timezone.now()
        if user.locked_until and user.locked_until > now:
            mins = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
            raise BusinessError("locked", f"Too many wrong passwords. Try again in {mins} minutes, or ask HQ to reset it.", 429)
        if not user.has_usable_password() or not user.check_password(request.data.get("password", "")):
            if user.has_usable_password():
                user.failed_logins += 1
                if user.failed_logins >= LOCK_AFTER:
                    user.failed_logins, user.locked_until = 0, now + LOCK_FOR
                    audit.log("auth.locked", actor=user, entity="User", entity_id=user.pk)
                user.save(update_fields=["failed_logins", "locked_until"])
            raise BusinessError("password_wrong", "Wrong password", 401)
        if user.failed_logins or user.locked_until:
            user.failed_logins, user.locked_until = 0, None
            user.save(update_fields=["failed_logins", "locked_until"])
        if user.must_change_password and user.password_expires_at and user.password_expires_at < now:
            audit.log("auth.starting_password_expired", actor=user, entity="User", entity_id=user.pk)
            raise BusinessError("password_expired", "Your starting password has expired. Ask HQ to give you a new one.", 401)
        if user.mfa_enabled:
            if not mfa.verify(user, code):
                raise BusinessError("mfa_wrong", "That authenticator code didn't match. Use the newest 6-digit code.", 401)
            if user.must_change_password:
                return _new_password_required(user, mfa_ok=True)
            return _tokens(user)
        if mfa.sms_available():
            _check_sms_code(phone, code)
        if user.must_change_password:
            return _new_password_required(user, mfa_ok=False)
        if mfa.required_for(user):
            audit.log("mfa.setup_started", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk)
            return Response(mfa.start_setup(user))
        return _tokens(user)

    # ---- client app: members sign in with mobile + password (auth/member/login), not SMS codes ----
    if not settings.SEDUISANT.get("CLIENT_OTP"):
        raise BusinessError("use_password", "Sign in with your mobile number and password.", 400)
    _check_sms_code(phone, code)
    if user and user.is_internal and user.has_usable_password() \
            and not user.check_password(request.data.get("password", "")):
        raise BusinessError("password_wrong", "Wrong password", 401)
    if user is None:
        from people.models import Client
        user = User.objects.create_user(phone, name=request.data.get("name") or "New client", role=Role.CLIENT)
        Client.objects.create(user=user, code=f"C{secrets.token_hex(3).upper()}")
    if not user.is_active:
        raise BusinessError("inactive", "This account is disabled", 403)
    return _tokens(user)


MIN_PASSWORD = 8
LOCK_AFTER, LOCK_FOR = 5, timedelta(minutes=15)


def change_login_phone(user, raw, by):
    """Change the mobile number someone signs in with (staff or client). Their password and authenticator stay the
    same; the old number stops working. If a client was using the number, she keeps it only as a contact number
    (staff) or the change is refused (client). Audited, and the person is told in the app."""
    from core.notify import notify
    new = normalise_phone(raw or "")
    if not 10 <= len(new) <= 16:
        raise BusinessError("bad_phone", "Enter a valid mobile number, e.g. 012-345 6789.")
    if new == user.phone:
        raise BusinessError("same_phone", "That's already their number.")
    if user.role == Role.OWNER and by.role != Role.OWNER:
        raise BusinessError("owner_only", "Only the Owner can change the Owner's number.", 403)
    clash = User.objects.filter(phone=new).exclude(pk=user.pk).first()
    if clash and (clash.is_internal or not user.is_internal):
        who = f"{clash.name}" + (f" (client {clash.client.code})" if hasattr(clash, "client") else "")
        raise BusinessError("phone_taken", f"{new} is already used to sign in by {who}.")
    note = ""
    if clash:      # a client registered with this staff member's new number: she keeps it as a contact number
        from people.models import Client
        clash.phone = f"~{clash.client.code}"[:20] if hasattr(clash, "client") else f"~c{clash.pk}"
        clash.save(update_fields=["phone"])
        if hasattr(clash, "client") and not clash.client.contact_phone:
            Client.objects.filter(pk=clash.client.pk).update(contact_phone=new)
        note = f"{clash.name} (client) also used this number; she keeps it as a contact number."
    old = user.phone
    user.phone = new
    user.save(update_fields=["phone"])
    if not old.startswith("~"):
        PhoneHistory.objects.create(user=user, phone=old, changed_by=by)
    if not user.is_internal and hasattr(user, "client") and user.client.contact_phone in (new, old):
        from people.models import Client
        Client.objects.filter(pk=user.client.pk).update(contact_phone="")
    audit.log("user.phone_change" if user.is_internal else "client.phone_change", actor=by, entity="User",
              entity_id=user.pk, outlet=getattr(user, "outlet_id", None), before={"phone": old},
              after={"phone": new, "user": user.name, "note": note})
    notify(user, "account", "Your sign-in number changed",
           f"From now on, sign in with {new}. Your password stays the same. If you didn't ask for this, tell HQ.")
    return note


STARTING_PASSWORD_DAYS = 7
NEW_PW_SALT, NEW_PW_MAX_AGE = "staff-new-password", 900


def set_starting_password(user, raw=None, hashed=None, days=STARTING_PASSWORD_DAYS):
    """A password HQ gives someone: it must be changed at first sign-in and stops working after `days`."""
    if hashed:
        user.password = hashed
    else:
        user.set_password(raw)
    user.must_change_password = True
    user.password_expires_at = timezone.now() + timedelta(days=days)
    user.failed_logins, user.locked_until = 0, None


def _new_password_required(user, mfa_ok):
    """Sign-in step: the person must choose their own password before going further."""
    token = signing.dumps({"u": user.pk, "m": mfa_ok, "p": user.password[-16:]}, salt=NEW_PW_SALT)
    return Response({"password_change_required": True, "change_token": token, "name": user.name})


def check_new_password(pw, user=None):
    pw = pw or ""
    if len(pw) < MIN_PASSWORD:
        raise BusinessError("weak_password", f"Use at least {MIN_PASSWORD} characters.")
    if (pw.isdigit() and len(set(pw)) < 3) or (user and pw.replace(" ", "") in user.phone):
        raise BusinessError("weak_password", "That password is too easy to guess. Mix letters and numbers.")
    return pw


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def member_login(request):
    """Client app: mobile number + password."""
    phone = normalise_phone(request.data.get("phone", ""))
    password = request.data.get("password", "")
    user = User.objects.filter(phone=phone).first()
    wrong = BusinessError("login_wrong", "That mobile number and password don't match.", 401)
    if user is None or user.role != Role.CLIENT:
        if user is not None and user.is_internal:
            raise BusinessError("staff_account", "This is a staff number. Please sign in on the staff console.", 403)
        raise wrong
    now = timezone.now()
    if user.locked_until and user.locked_until > now:
        mins = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise BusinessError("locked", f"Too many wrong passwords. Try again in {mins} minutes, or ask the front desk to reset it.", 429)
    if not user.has_usable_password():
        raise BusinessError("no_password", "You don't have a password yet. Ask the front desk at your next visit and "
                                           "they'll set one up for you.", 401)
    if not user.is_active:
        raise BusinessError("inactive", "This account is disabled", 403)
    if not user.check_password(password):
        user.failed_logins += 1
        if user.failed_logins >= LOCK_AFTER:
            user.failed_logins, user.locked_until = 0, now + LOCK_FOR
            audit.log("auth.locked", actor=user, entity="User", entity_id=user.pk)
        user.save(update_fields=["failed_logins", "locked_until"])
        raise wrong
    if user.failed_logins or user.locked_until:
        user.failed_logins, user.locked_until = 0, None
        user.save(update_fields=["failed_logins", "locked_until"])
    return _tokens(user)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def member_register(request):
    """Client app: new members sign up with mobile, name and password. Existing numbers can't be claimed here."""
    from people.models import Client
    phone = normalise_phone(request.data.get("phone", ""))
    name = (request.data.get("name") or "").strip()
    if not 10 <= len(phone) <= 16:
        raise BusinessError("bad_phone", "Enter a valid mobile number")
    if len(name) < 2:
        raise BusinessError("bad_name", "Enter your name")
    if User.objects.filter(phone=phone).exists() or Client.objects.filter(contact_phone=phone).exists():
        raise BusinessError("already_member", "This number is already registered. Sign in, or ask the front desk to set "
                                              "your password if you haven't got one.", 409)
    pw = check_new_password(request.data.get("password"))
    user = User.objects.create_user(phone, pw, name=name[:120], role=Role.CLIENT)
    Client.objects.create(user=user, code=f"C{secrets.token_hex(3).upper()}", source="App")
    audit.log("member.register", actor=user, entity="User", entity_id=user.pk)
    return _tokens(user)


@api_view(["POST"])
def change_password(request):
    """Any signed-in user. Members with a temporary password are sent here first."""
    u = request.user
    if u.has_usable_password() and not u.must_change_password and not u.check_password(request.data.get("old_password", "")):
        raise BusinessError("password_wrong", "Your current password is wrong.", 400)
    pw = check_new_password(request.data.get("new_password"), u)
    if u.has_usable_password() and u.check_password(pw):
        raise BusinessError("same_password", "Choose a password different from the current one.")
    u.set_password(pw)
    u.must_change_password, u.password_expires_at = False, None
    u.save(update_fields=["password", "must_change_password", "password_expires_at"])
    audit.log("auth.password_change", actor=u, entity="User", entity_id=u.pk)
    return Response(MeSerializer(u).data)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def staff_new_password(request):
    """Staff first sign-in (or after HQ set a password): choose your own password, then set up the authenticator."""
    try:
        data = signing.loads(request.data.get("change_token", ""), salt=NEW_PW_SALT, max_age=NEW_PW_MAX_AGE)
    except signing.BadSignature:
        raise BusinessError("token_expired", "This step timed out. Sign in again.", 401)
    user = User.objects.filter(pk=data.get("u"), is_active=True).first()
    if user is None or not user.must_change_password or user.password[-16:] != data.get("p"):
        raise BusinessError("token_expired", "This step timed out. Sign in again.", 401)
    pw = check_new_password(request.data.get("new_password"), user)
    if user.check_password(pw):
        raise BusinessError("same_password", "Choose a password different from the starting one.")
    user.set_password(pw)
    user.must_change_password, user.password_expires_at = False, None
    user.save(update_fields=["password", "must_change_password", "password_expires_at"])
    audit.log("auth.password_change", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk,
              after={"via": "first sign-in"})
    if not data.get("m") and mfa.required_for(user):
        audit.log("mfa.setup_started", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk)
        return Response(mfa.start_setup(user))
    return _tokens(user)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def mfa_confirm(request):
    """Step 3 (first sign-in only): the code from the freshly scanned authenticator turns MFA on and signs in."""
    user = mfa.user_from_setup_token(request.data.get("setup_token", ""))
    if user is None:
        raise BusinessError("setup_expired", "Set-up timed out. Sign in again to get a new QR code.", 401)
    if not mfa.verify(user, request.data.get("code")):
        raise BusinessError("mfa_wrong", "That code didn't match. Check the phone's time is automatic and try the newest code.", 401)
    user.mfa_enabled = True
    user.save(update_fields=["mfa_enabled"])
    audit.log("mfa.enabled", actor=user, outlet=user.outlet_id, entity="User", entity_id=user.pk)
    return _tokens(user)


class MeSerializer(serializers.ModelSerializer):
    caps = serializers.SerializerMethodField()
    outlet_name = serializers.CharField(source="outlet.name", default=None)
    staff_id = serializers.IntegerField(source="staff_profile.id", default=None)
    client_id = serializers.IntegerField(source="client.id", default=None)
    is_beautician = serializers.BooleanField(source="staff_profile.is_beautician", default=False)

    class Meta:
        model = User
        fields = ["id", "name", "phone", "role", "outlet", "outlet_name", "caps", "staff_id", "client_id", "is_beautician",
                  "mfa_enabled", "must_change_password", "client_access", "pricing_rule", "language", "duty_locked"]

    duty_locked = serializers.SerializerMethodField()

    def get_duty_locked(self, u):
        from core import duty
        return duty.locked(u)

    client_access = serializers.SerializerMethodField()
    pricing_rule = serializers.SerializerMethodField()

    def get_pricing_rule(self, u):
        if u.role == "CLIENT":
            return None
        from sales.discount import rule
        return rule()

    def get_caps(self, u):
        return sorted(caps_for(u))

    def get_client_access(self, u):
        if u.role == "CLIENT":
            return None
        from people.visibility import scope_for
        return scope_for(u)


@api_view(["GET"])
def me(request):
    return Response(MeSerializer(request.user).data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def my_language(request):
    """EN | 中文: the language for notifications and PDFs (the screens keep their own choice per device)."""
    from core.i18n import LANGS
    lang = str(request.data.get("language", "")).lower()
    if lang not in LANGS:
        raise BusinessError("bad_language", "Language must be en or zh")
    request.user.language = lang
    request.user.save(update_fields=["language"])
    return Response({"language": lang})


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

    # What an outlet manager may change at her own outlet. Not: code, name, app visibility, active, and the
    # clock-in controls (GPS radius, outlet network), which stay with HQ.
    MANAGER_FIELDS = {"address", "phone", "latitude", "longitude", "slot_minutes", "buffer_minutes",
                      "max_app_bookings_per_day"}

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        if self.action in ("update", "partial_update", "set_hours"):
            return [HasCap.of("outlets.manage", "outlet.settings")()]
        return [HasCap.of("outlets.manage")()]

    def _own_outlet_only(self, outlet, fields=()):
        u = self.request.user
        if u.has_cap("outlets.manage"):
            return
        if outlet.pk != u.outlet_id:
            raise BusinessError("forbidden", "You can only change your own outlet.", 403)
        blocked = set(fields) - self.MANAGER_FIELDS
        if blocked:
            raise BusinessError("forbidden", "Only HQ can change: " + ", ".join(sorted(blocked)), 403)

    def perform_create(self, serializer):
        super().perform_create(serializer)
        audit.log("outlet.create", outlet=serializer.instance, entity="Outlet", entity_id=serializer.instance.pk,
                  after=serializer.data)

    def perform_update(self, serializer):
        self._own_outlet_only(serializer.instance, serializer.validated_data.keys())
        before = OutletSerializer(serializer.instance).data
        super().perform_update(serializer)
        audit.log("outlet.update", outlet=serializer.instance, entity="Outlet", entity_id=serializer.instance.pk,
                  before={k: v for k, v in before.items() if k not in ("hours", "rooms")},
                  after={k: v for k, v in serializer.data.items() if k not in ("hours", "rooms")})

    def perform_destroy(self, instance):
        raise BusinessError("not_allowed", "Outlets are deactivated, not deleted. Switch it off instead.", 400)

    @action(detail=True, methods=["put"], url_path="hours")
    def set_hours(self, request, pk=None):
        outlet = self.get_object()
        self._own_outlet_only(outlet)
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
    other_outlets = serializers.PrimaryKeyRelatedField(source="staff_profile.other_outlets", many=True, required=False,
                                                       queryset=Outlet.objects.all())
    password = serializers.CharField(write_only=True, required=False, min_length=8)
    staff_id = serializers.IntegerField(source="staff_profile.id", read_only=True, default=None)
    phone_note = serializers.SerializerMethodField()

    def get_phone_note(self, u):
        return getattr(u, "_phone_note", "")
    access_groups = serializers.PrimaryKeyRelatedField(many=True, required=False,
                                                       queryset=AccessGroup.objects.all())
    leave_entitlements = serializers.ListField(child=serializers.DictField(), write_only=True, required=False)

    previous_phones = serializers.SerializerMethodField()

    last_day = serializers.SerializerMethodField()

    def get_last_day(self, u):
        sp = getattr(u, "staff_profile", None)
        return sp.last_day.isoformat() if sp and sp.last_day else None

    def get_previous_phones(self, u):
        return [{"phone": h.phone, "used_until": h.used_until, "changed_by": getattr(h.changed_by, "name", "")}
                for h in u.phone_history.select_related("changed_by")]

    class Meta:
        model = User
        fields = ["id", "name", "phone", "email", "staff_code", "role", "outlet", "is_active", "extra_caps",
                  "revoked_caps", "caps", "is_beautician", "password", "staff_id", "leave_entitlements", "mfa_enabled", "access_groups", "previous_phones",
                  "other_outlets", "phone_note", "last_day"]
        read_only_fields = ["mfa_enabled"]
        extra_kwargs = {"phone": {"validators": []}}     # checked (after tidying the number) in validate / change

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

    def validate_access_groups(self, groups):
        from core.permissions import OWNER_ONLY_GRANT
        old = set(self.instance.access_groups.all()) if self.instance else set()
        changed = set(groups) ^ old
        if any(set(g.caps or []) & OWNER_ONLY_GRANT for g in changed) and self.context["request"].user.role != Role.OWNER:
            raise serializers.ValidationError("Only the Owner can add people to (or remove them from) a group with "
                                              "salary / payroll access")
        return groups

    def validate(self, data):
        if self.instance is None and data.get("phone"):
            p = normalise_phone(data["phone"])
            clash = User.objects.filter(phone=p).first()
            if clash and (clash.is_internal or data.get("role") == Role.CLIENT):
                state = "" if clash.is_active else ", switched off"
                raise serializers.ValidationError({"phone": f"{p} is already the sign-in number of {clash.name} "
                                                            f"({clash.get_role_display()}{state}). Open that person in "
                                                            "Users & Roles instead of adding a new one."})
            # a client account with this number (e.g. she is also a customer): allowed, see create()
        if data.get("role") == Role.OWNER and self.context["request"].user.role != Role.OWNER:
            raise serializers.ValidationError("Only the Owner can create another Owner")
        return data

    def create(self, data):
        from people.models import StaffProfile
        spd = data.pop("staff_profile", {})
        beautician = spd.get("is_beautician", data.get("role") == Role.STAFF)
        others = spd.get("other_outlets")
        data["phone"] = normalise_phone(data["phone"])
        note = ""
        clash = User.objects.filter(phone=data["phone"]).first()
        if clash is not None and not clash.is_internal:
            # a client signed up with this number: she keeps it as her contact number (her records stay hers)
            from people.models import Client
            clash.phone = f"~{clash.client.code}"[:20] if hasattr(clash, "client") else f"~c{clash.pk}"
            clash.save(update_fields=["phone"])
            if hasattr(clash, "client") and not clash.client.contact_phone:
                Client.objects.filter(pk=clash.client.pk).update(contact_phone=data["phone"])
            note = f"{clash.name} (client) also used this number; she keeps it as her contact number."
        password = data.pop("password", None)
        ents = data.pop("leave_entitlements", None)
        groups = data.pop("access_groups", None)
        user = User.objects.create_user(data.pop("phone"), password, **data)
        if groups:
            user.access_groups.set(groups)
        if password and user.is_internal:
            set_starting_password(user, password)          # they choose their own at first sign-in
            user.save()
        if user.role != Role.CLIENT:
            from workforce import services as wf
            sp = StaffProfile.objects.create(user=user, is_beautician=beautician)
            if others:
                sp.other_outlets.set([o for o in others if o.pk != user.outlet_id])
            wf.ensure_entitlements(sp)
            if ents:
                wf.set_entitlements(sp, timezone.localdate().year, ents, by=self.context["request"].user)
        audit.log("user.create", entity="User", entity_id=user.pk,
                  after={"name": user.name, "phone": user.phone, "role": user.role, "outlet": user.outlet_id,
                         "password_set": bool(password), "groups": [g.name for g in groups or []], "note": note})
        user._phone_note = note
        return user

    def update(self, user, data):
        sp = data.pop("staff_profile", None)
        ents = data.pop("leave_entitlements", None)
        if ents and hasattr(user, "staff_profile"):
            from workforce import services as wf
            wf.set_entitlements(user.staff_profile, timezone.localdate().year, ents, by=self.context["request"].user)
        pw_changed = bool(data.get("password"))
        if pw_changed:
            set_starting_password(user, data.pop("password"))    # they choose their own at next sign-in
        before = {"name": user.name, "phone": user.phone, "role": user.role, "outlet": user.outlet_id,
                  "also_works_at": sorted(user.staff_profile.other_outlets.values_list("name", flat=True)) if hasattr(user, "staff_profile") else [],
                  "extra": user.extra_caps, "revoked": user.revoked_caps, "active": user.is_active,
                  "groups": sorted(user.access_groups.values_list("name", flat=True))}
        if "phone" in data:
            new_phone = data.pop("phone")
            if normalise_phone(new_phone or "") != user.phone:
                change_login_phone(user, new_phone, self.context["request"].user)
        user = super().update(user, data)
        if sp is not None and hasattr(user, "staff_profile"):
            user.staff_profile.is_beautician = sp.get("is_beautician", user.staff_profile.is_beautician)
            user.staff_profile.save(update_fields=["is_beautician"])
            if "other_outlets" in sp:
                user.staff_profile.other_outlets.set([o for o in sp["other_outlets"] if o.pk != user.outlet_id])
        audit.log("user.update", entity="User", entity_id=user.pk, before=before,
                  after={"name": user.name, "phone": user.phone, "role": user.role, "outlet": user.outlet_id,
                         "also_works_at": sorted(user.staff_profile.other_outlets.values_list("name", flat=True)) if hasattr(user, "staff_profile") else [],
                         "extra": user.extra_caps, "revoked": user.revoked_caps, "active": user.is_active,
                         "groups": sorted(user.access_groups.values_list("name", flat=True)),
                         "password_changed": pw_changed})
        if pw_changed:
            audit.log("auth.password_reset_by_admin", entity="User", entity_id=user.pk, after={"user": user.name})
            from core.sessions import sign_out_everywhere
            sign_out_everywhere(user)             # the old password's sign-ins end too
        return user


class UserViewSet(viewsets.ModelViewSet):
    serializer_class = UserSerializer
    permission_classes = [HasCap.of("users.manage")]
    filterset_fields = ["role", "outlet", "is_active"]
    http_method_names = ["get", "post", "patch"]

    def get_queryset(self):
        return User.objects.exclude(role=Role.CLIENT).filter(deleted_at__isnull=True) \
            .select_related("staff_profile", "outlet").order_by("name")

    @action(detail=False, methods=["get", "post"], url_path="starting-password")
    def starting_password(self, request):
        """Staff who haven't activated their account yet (never set up the authenticator). Active users, the Owner
        and the person doing this are never touched. GET lists them; POST {password, user_ids?} gives them all (or
        the chosen ones) one starting password: changed at first sign-in, then the authenticator is set up; it stops
        working after 7 days. Owner and HQ Admin only."""
        if request.user.role not in (Role.OWNER, Role.HQ_ADMIN):
            raise BusinessError("forbidden", "Only the Owner or HQ Admin can set starting passwords.", 403)
        qs = User.objects.filter(is_active=True, mfa_enabled=False).exclude(role__in=[Role.CLIENT, Role.OWNER]) \
            .exclude(pk=request.user.pk).select_related("outlet").order_by("outlet__code", "name")
        if request.method == "GET":
            now = timezone.now()
            return Response([{"id": u.pk, "name": u.name, "phone": u.phone, "role": u.role,
                              "outlet": getattr(u.outlet, "code", ""), "staff_code": u.staff_code,
                              "starting_password": u.must_change_password, "expires_at": u.password_expires_at,
                              "expired": bool(u.password_expires_at and u.password_expires_at < now)} for u in qs])
        ids = request.data.get("user_ids")
        if ids:
            qs = qs.filter(pk__in=ids)
        users = list(qs)
        if not users:
            raise BusinessError("nobody", "Everyone selected has already activated their account.")
        from django.contrib.auth.hashers import make_password
        hashed = make_password(check_new_password(request.data.get("password")))   # hashed once: quick for everyone
        for u in users:
            set_starting_password(u, hashed=hashed)
        User.objects.bulk_update(users, ["password", "must_change_password", "password_expires_at", "failed_logins",
                                         "locked_until"])
        audit.log("auth.starting_password_set", entity="User", entity_id="many",
                  after={"count": len(users), "days": STARTING_PASSWORD_DAYS,
                         "users": [f"{u.staff_code or u.pk} {u.name}" for u in users]})
        return Response({"updated": len(users), "expires_at": users[0].password_expires_at})

    @action(detail=True, methods=["post"], url_path="reset-mfa")
    def reset_mfa(self, request, pk=None):
        """Lost or new phone: the staff member sets up the authenticator again at their next sign-in."""
        target = self.get_object()
        if target.role == Role.OWNER and request.user.role != Role.OWNER:
            raise BusinessError("forbidden", "Only the Owner can reset the Owner's authenticator", 403)
        target.mfa_enabled, target.mfa_secret, target.mfa_last_step = False, "", 0
        target.save(update_fields=["mfa_enabled", "mfa_secret", "mfa_last_step"])
        audit.log("mfa.reset", outlet=target.outlet_id, entity="User", entity_id=target.pk, after={"user": target.name})
        notify(target, "security", "Your authenticator was reset", "Scan a new QR code at your next sign-in.")
        return Response({"ok": True})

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

    def to_representation(self, n):
        d = super().to_representation(n)
        req = self.context.get("request")
        lang = getattr(getattr(req, "user", None), "language", "en")
        if lang == "zh":
            from core.i18n import tr
            d["title"], d["body"] = tr(d.get("title") or ""), tr(d.get("body") or "")
        return d


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user)

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        self.get_queryset().filter(pk=pk, read_at__isnull=True).update(read_at=timezone.now())
        return Response({"ok": True})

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
            qs = (qs.exclude(action__startswith="payroll.").exclude(action__startswith="salary.")
                  .exclude(entity__startswith="payroll").exclude(entity__startswith="commission/statements")
                  .exclude(entity__startswith="admin/compensation"))
        # The per-employee extra-hours payment setting is HR-only.
        if not (u.has_cap("hr.manage") or u.has_cap("payroll.view")):
            qs = qs.exclude(entity__startswith="hr/").exclude(entity="ExtraHoursPermission")
        p = self.request.query_params
        if p.get("from"):
            qs = qs.filter(at__date__gte=p["from"])
        if p.get("to"):
            qs = qs.filter(at__date__lte=p["to"])
        if p.get("q"):
            t = p["q"]
            qs = qs.filter(Q(action__icontains=t) | Q(entity__icontains=t) | Q(entity_id=t) | Q(actor__name__icontains=t))
        if p.get("kind") == "business":
            qs = qs.exclude(action__startswith="request.")
        elif p.get("kind") == "requests":
            qs = qs.filter(action__startswith="request.")
        elif p.get("kind") == "security":
            qs = qs.filter(Q(action__startswith="auth.") | Q(action__contains=".denied") | Q(pin_used=True)
                           | Q(action__startswith="pin"))
        return qs

    def list(self, request, *args, **kwargs):
        if request.query_params.get("export") == "csv":
            return self._csv(self.filter_queryset(self.get_queryset()))
        return super().list(request, *args, **kwargs)

    def _csv(self, qs):
        import csv
        from django.http import StreamingHttpResponse

        class Echo:
            def write(self, v):
                return v
        w = csv.writer(Echo())
        audit.log("audit.export", after={k: v for k, v in self.request.query_params.items()})

        def gen():
            yield "\ufeff" + w.writerow(["When", "User", "Role", "Outlet", "Action", "Entity", "ID", "PIN",
                                          "IP", "Device", "Before", "After", "Hash"])
            for e in qs[:100000].iterator():
                yield w.writerow([timezone.localtime(e.at).strftime("%Y-%m-%d %H:%M:%S"),
                                  e.actor.name if e.actor else "System", e.actor_role,
                                  e.outlet.name if e.outlet else "", e.action, e.entity, e.entity_id,
                                  "yes" if e.pin_used else "", e.ip or "", e.device,
                                  json.dumps(e.before, default=str) if e.before else "",
                                  json.dumps(e.after, default=str) if e.after else "", e.hash])
        r = StreamingHttpResponse(gen(), content_type="text/csv; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="audit-{timezone.localdate():%Y%m%d}.csv"'
        return r

    @action(detail=False, methods=["get"])
    def requests(self, request):
        """Every API call (reads included), newest first. Filters: q (path), user, method, status (ok/denied/error), from, to."""
        from core.models import ApiRequestLog
        u = request.user
        qs = ApiRequestLog.objects.select_related("user")
        if not u.has_cap("audit.all"):
            qs = qs.filter(outlet_id=u.outlet_id)
        if not u.has_cap("payroll.view"):
            qs = qs.exclude(path__startswith="/api/payroll").exclude(path__startswith="/api/salaries") \
                   .exclude(path__startswith="/api/payslips").exclude(path__startswith="/api/commission/statements")
        p = request.query_params
        if p.get("from"):
            qs = qs.filter(at__date__gte=p["from"])
        if p.get("to"):
            qs = qs.filter(at__date__lte=p["to"])
        if p.get("q"):
            qs = qs.filter(Q(path__icontains=p["q"]) | Q(user__name__icontains=p["q"]) | Q(user__phone__icontains=p["q"]))
        if p.get("user"):
            qs = qs.filter(user_id=p["user"])
        if p.get("method"):
            qs = qs.filter(method=p["method"].upper())
        st = p.get("status")
        if st == "ok":
            qs = qs.filter(status__lt=400)
        elif st == "denied":
            qs = qs.filter(status__in=[401, 403, 429])
        elif st == "error":
            qs = qs.filter(status__gte=400).exclude(status__in=[401, 403, 429])
        if p.get("export") == "csv":
            import csv
            from django.http import StreamingHttpResponse

            class Echo:
                def write(self, v):
                    return v
            w = csv.writer(Echo())
            audit.log("audit.export_requests", after={k: v for k, v in p.items()})

            def gen():
                yield "\ufeff" + w.writerow(["When", "User", "Role", "Method", "Path", "Query", "Status", "ms", "IP", "Device"])
                for e in qs[:200000].iterator():
                    yield w.writerow([timezone.localtime(e.at).strftime("%Y-%m-%d %H:%M:%S"),
                                      e.user.name if e.user else ("System job" if e.method == "JOB" else "Not signed in"),
                                      e.role, e.method, e.path, json.dumps(e.query) if e.query else "", e.status, e.ms,
                                      e.ip or "", e.user_agent])
            r = StreamingHttpResponse(gen(), content_type="text/csv; charset=utf-8")
            r["Content-Disposition"] = f'attachment; filename="api-calls-{timezone.localdate():%Y%m%d}.csv"'
            return r
        page = self.paginate_queryset(qs)
        rows = [{"id": e.id, "at": e.at, "user": e.user_id, "user_name": e.user.name if e.user else None, "role": e.role,
                 "method": e.method, "path": e.path, "query": e.query, "status": e.status, "ms": e.ms, "ip": e.ip,
                 "device": e.user_agent} for e in page]
        return self.get_paginated_response(rows)

    @action(detail=False, methods=["get"])
    def verify(self, request):
        """Re-computes the hash chain: proves nothing was edited or removed."""
        if not request.user.has_cap("audit.all"):
            raise BusinessError("forbidden", "HQ only", 403)
        ok, bad = audit.verify_chain()
        return Response({"ok": ok, "first_bad_id": bad, "entries": AuditLog.objects.count()})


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
            # net of refunds, matching "Sales by outlet" and the Transactions page
            "sales_today": (lambda t: (t["s"] or 0) - (t["r"] or 0))(inv.aggregate(s=Sum("total"), r=Sum("refunded"))),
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
    today = timezone.localdate()
    d_from = date.fromisoformat(request.query_params.get("from") or today.replace(day=1).isoformat())
    d_to = date.fromisoformat(request.query_params.get("to") or today.isoformat())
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


@api_view(["GET", "PUT"])
@permission_classes([AllowAny])
def config(request):
    """Public app settings (currency). PUT: HQ / Owner switch the currency (MYR or SGD)."""
    if request.method == "PUT":
        u = request.user
        if not (u.is_authenticated and u.has_cap("settings.manage")):
            raise BusinessError("forbidden", "Only HQ can change system settings", 403)
        new = str(request.data.get("currency", "")).upper()
        if new not in currency.CURRENCIES:
            raise BusinessError("bad_currency", "Currency must be MYR or SGD")
        old = currency.code()
        SystemSetting.objects.update_or_create(key="CURRENCY", defaults={"value": new})
        cache.delete("setting:CURRENCY")
        audit.log("settings.currency", entity="SystemSetting", entity_id="CURRENCY",
                  before={"currency": old}, after={"currency": new})
    c = currency.info()
    from core import conf
    return Response({**c, "currencies": list(currency.CURRENCIES.values()), "timezone": settings.TIME_ZONE,
                     "online_payments": bool(conf.get("ONLINE_PAYMENTS")),
                     "shop_prices": bool(conf.get("APP_PRODUCT_PRICES"))})


PRIVACY_FIELDS = {"company": "Company name", "registration_no": "SSM registration no.", "address": "Address",
                  "email": "Privacy contact email", "phone": "Privacy contact phone", "officer": "Data protection officer (name or role)",
                  "updated": "Notice last updated (YYYY-MM-DD)"}


@api_view(["GET", "PUT"])
@permission_classes([AllowAny])
def privacy(request):
    """Who to contact about personal data, shown on the public privacy notice. PUT: HQ (settings.manage)."""
    s = SystemSetting.objects.filter(key="PRIVACY_CONTACT").first()
    cur = {k: str((s.value if s is not None and isinstance(s.value, dict) else {}).get(k, "") or "") for k in PRIVACY_FIELDS}
    if request.method == "PUT":
        u = request.user
        if not (u.is_authenticated and u.has_cap("settings.manage")):
            raise BusinessError("forbidden", "Only HQ can change system settings", 403)
        new = {k: str(request.data.get(k, cur[k]) or "").strip()[:300] for k in PRIVACY_FIELDS}
        SystemSetting.objects.update_or_create(key="PRIVACY_CONTACT", defaults={"value": new})
        audit.log("settings.privacy", entity="SystemSetting", entity_id="PRIVACY_CONTACT", before=cur, after=new)
        cur = new
    if not cur["company"]:
        e = SystemSetting.objects.filter(key="PAYROLL_EMPLOYER").first()
        cur["company"] = (e.value.get("name") if e is not None and isinstance(e.value, dict) else "") or "Séduisant"
    return Response({"values": cur, "labels": PRIVACY_FIELDS})


@api_view(["POST"])
@permission_classes([HasCap.of("settings.manage")])
def sentry_test(request):
    """HQ: send a test error to error monitoring (Sentry), to check it's connected."""
    from django.conf import settings as dj
    if not getattr(dj, "SENTRY_DSN", ""):
        raise BusinessError("not_configured", "Error monitoring isn't connected: set SENTRY_DSN on Render first")
    audit.log("settings.sentry_test", entity="SystemSetting", entity_id="SENTRY")
    raise RuntimeError("Séduisant test error (sent on purpose from Settings)")


# ---------------------------------------------------------------- deleting client / staff accounts
def _account_views():
    from rest_framework.decorators import api_view, permission_classes
    from rest_framework.permissions import IsAuthenticated
    from core import user_delete

    @api_view(["GET", "POST"])
    @permission_classes([IsAuthenticated])
    def account_delete(request, user_id):
        """GET: what would stop this account being deleted. POST {reason}: delete it (Owner / HQ Admin)."""
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            raise BusinessError("not_found", "That account doesn't exist.", 404)
        user_delete._may(request.user, user)
        if request.method == "GET":
            return Response(user_delete.check(user))
        return Response(user_delete.delete(user, request.user, str(request.data.get("reason", ""))))

    @api_view(["POST"])
    @permission_classes([IsAuthenticated])
    def account_resign(request, user_id):
        """Staff resigning: {last_day: 'YYYY-MM-DD' | null, note}. HR / Owner / HQ Admin."""
        from datetime import date as _d
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            raise BusinessError("not_found", "That account doesn't exist.", 404)
        v = request.data.get("last_day")
        try:
            day = _d.fromisoformat(str(v)[:10]) if v else None
        except ValueError:
            raise BusinessError("bad_date", "Enter her last working day.")
        return Response(user_delete.resign(user, request.user, day, str(request.data.get("note", ""))))

    @api_view(["POST"])
    @permission_classes([IsAuthenticated])
    def account_sign_out(request, user_id):
        """Sign a staff member or client out of every phone, tablet and computer. Owner / HQ Admin / users.manage."""
        from core.sessions import sign_out_everywhere
        user = User.objects.filter(pk=user_id).first()
        if user is None:
            raise BusinessError("not_found", "That account doesn't exist.", 404)
        if not (request.user.role in (Role.OWNER, Role.HQ_ADMIN) or request.user.has_cap("users.manage")):
            raise BusinessError("forbidden", "Only admins can sign people out.", 403)
        if user.role == Role.OWNER and request.user.role != Role.OWNER:
            raise BusinessError("forbidden", "Only the Owner can sign the Owner out.", 403)
        sign_out_everywhere(user)
        audit.log("auth.sign_out_everywhere", actor=request.user, entity="User", entity_id=user.pk,
                  after={"user": user.name, "self": user.pk == request.user.pk})
        return Response({"ok": True})

    return account_delete, account_resign, account_sign_out


account_delete, account_resign, account_sign_out = _account_views()
