import hashlib
import json

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone


class Role(models.TextChoices):
    OWNER = "OWNER", "Owner"
    HQ_ADMIN = "HQ_ADMIN", "HQ Admin"
    HR_ADMIN = "HR_ADMIN", "HR Admin"
    OUTLET_MANAGER = "OUTLET_MANAGER", "Outlet Manager"
    FRONT_DESK = "FRONT_DESK", "Front Desk"
    STAFF = "STAFF", "Staff / Beautician"
    ACCOUNTS = "ACCOUNTS", "Accounts / Finance"
    CLIENT = "CLIENT", "Client"


class UserManager(BaseUserManager):
    def create_user(self, phone, password=None, **extra):
        user = self.model(phone=phone, **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, phone, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True, role=Role.OWNER)
        user = self.create_user(phone, password, **extra)
        # The Owner is staff too (My Work pages, payslip, leave), so give them a staff profile.
        from people.models import StaffProfile
        from workforce.services import ensure_entitlements
        sp, _ = StaffProfile.objects.get_or_create(user=user, defaults={"is_beautician": False})
        ensure_entitlements(sp)
        return user


class User(AbstractBaseUser, PermissionsMixin):
    """Single identity for internal users and clients. Login is by mobile number + password (staff add MFA)."""

    phone = models.CharField(max_length=20, unique=True)
    language = models.CharField(max_length=5, default="en", help_text="en / zh — screens, notifications and PDFs")
    # Authenticator-app MFA (TOTP) for staff. Secret is encrypted; last_step blocks code replay.
    mfa_secret = models.TextField(blank=True, default="")
    mfa_enabled = models.BooleanField(default=False)
    mfa_last_step = models.BigIntegerField(default=0)
    # Member (client) password sign-in: temporary passwords must be changed; repeated failures lock briefly.
    must_change_password = models.BooleanField(default=False)
    password_expires_at = models.DateTimeField(
        null=True, blank=True, help_text="A starting/temporary password stops working after this if it wasn't changed")
    failed_logins = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    staff_code = models.CharField(max_length=20, unique=True, null=True, blank=True)
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CLIENT, db_index=True)
    outlet = models.ForeignKey("core.Outlet", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="users", help_text="Home outlet for outlet-scoped roles")
    extra_caps = models.JSONField(default=list, blank=True, help_text="Capabilities granted on top of the role")
    revoked_caps = models.JSONField(default=list, blank=True, help_text="Capabilities removed from the role")
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False, help_text="Django admin site access")
    session_version = models.PositiveIntegerField(default=0, help_text="Bumped to sign the person out everywhere")
    deleted_at = models.DateTimeField(null=True, blank=True,
                                      help_text="Deleted by an admin; kept only because past records (sales, payroll) name them")
    date_joined = models.DateTimeField(default=timezone.now)

    def save(self, *args, **kwargs):
        # disabling an account signs it out everywhere (every existing sign-in stops at its next request)
        if self.pk and not self.is_active:
            was = type(self).objects.filter(pk=self.pk).values_list("is_active", flat=True).first()
            if was:
                self.session_version = (self.session_version or 0) + 1
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = list(set(kwargs["update_fields"]) | {"session_version"})
        super().save(*args, **kwargs)

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = ["name"]
    objects = UserManager()

    def __str__(self):
        return f"{self.name} ({self.get_role_display()})"

    @property
    def caps(self):
        from core.permissions import caps_for
        return caps_for(self)

    def has_cap(self, cap):
        return cap in self.caps

    def require(self, cap):
        if not self.has_cap(cap):
            raise PermissionDenied(f"Missing permission: {cap}")

    @property
    def is_internal(self):
        return self.role != Role.CLIENT


class Outlet(models.Model):
    class Region(models.TextChoices):
        JB = "JB", "Johor Bahru"
        KL = "KL", "Kuala Lumpur / Klang Valley"
        PENANG = "PENANG", "Penang"
        SG = "SG", "Singapore"
        OTHER = "OTHER", "Other"

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=120)
    region = models.CharField(max_length=8, choices=Region.choices, blank=True, db_index=True,
                              help_text="For regional reports")
    address = models.TextField()
    phone = models.CharField(max_length=30, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    geofence_m = models.PositiveIntegerField(default=60, help_text="Clock-in radius in metres")
    network_ips = models.JSONField(default=list, blank=True,
                                   help_text="Public IPs of the outlet Wi-Fi; clock-in must come from one of these")
    slot_minutes = models.PositiveSmallIntegerField(default=15)
    buffer_minutes = models.PositiveSmallIntegerField(default=10)
    max_app_bookings_per_day = models.PositiveIntegerField(default=200)
    visible_in_app = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class OperatingHours(models.Model):
    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="hours")
    weekday = models.PositiveSmallIntegerField(help_text="0=Monday … 6=Sunday")
    is_open = models.BooleanField(default=True)
    opens = models.TimeField(null=True, blank=True)
    closes = models.TimeField(null=True, blank=True)
    break_start = models.TimeField(null=True, blank=True)
    break_end = models.TimeField(null=True, blank=True)
    last_booking_minutes_before_close = models.PositiveSmallIntegerField(default=60)

    class Meta:
        unique_together = ("outlet", "weekday")
        ordering = ["outlet", "weekday"]


class Closure(models.Model):
    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="closures")
    date = models.DateField()
    reason = models.CharField(max_length=120)
    opens = models.TimeField(null=True, blank=True, help_text="Leave empty for full-day closure")
    closes = models.TimeField(null=True, blank=True)

    class Meta:
        unique_together = ("outlet", "date")


class Room(models.Model):
    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="rooms")
    name = models.CharField(max_length=40)
    room_type = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.outlet.code} {self.name}"


class AuditLog(models.Model):
    """Append-only, hash-chained log. Updates and deletes are blocked in Python and by a DB trigger."""

    at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    actor_role = models.CharField(max_length=20, blank=True)
    outlet = models.ForeignKey(Outlet, null=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=80, db_index=True)
    entity = models.CharField(max_length=60, blank=True)
    entity_id = models.CharField(max_length=40, blank=True)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    device = models.CharField(max_length=120, blank=True)
    pin_used = models.BooleanField(default=False)
    prev_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["outlet", "-at"]), models.Index(fields=["entity", "entity_id"])]

    def compute_hash(self):
        payload = json.dumps([self.prev_hash, self.at.isoformat(), self.actor_id, self.action, self.entity,
                              self.entity_id, self.before, self.after], sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk:
            raise PermissionDenied("Audit log entries cannot be changed")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Audit log entries cannot be deleted")


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=40)
    title = models.CharField(max_length=140)
    body = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at", "-created_at"])]


class OtpCode(models.Model):
    phone = models.CharField(max_length=20, db_index=True)
    code_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)


class DailyPin(models.Model):
    """One PIN per outlet per day. Stored hashed for checking and encrypted so HQ can reveal it."""

    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="pins")
    date = models.DateField()
    pin_hash = models.CharField(max_length=128)
    pin_encrypted = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    uses = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("outlet", "date")


class PinRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        DECLINED = "DECLINED"

    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="pin_requests")
    requested_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="pin_requests")
    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class SystemSetting(models.Model):
    """Key/value business settings editable by HQ without a deploy."""

    key = models.CharField(max_length=60, unique=True)
    value = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)


class AccessGroup(models.Model):
    """A user group (e.g. 'Finance', 'Sub admin', 'Senior beauticians'): the features it grants are added to the
    members' own role. Payroll features can only be put in a group by the Owner."""

    name = models.CharField(max_length=60, unique=True)
    description = models.CharField(max_length=200, blank=True)
    caps = models.JSONField(default=list, blank=True)
    members = models.ManyToManyField("core.User", blank=True, related_name="access_groups")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RoleSetting(models.Model):
    """HQ's changes to a role's default features (added / removed on top of the built-in defaults)."""

    role = models.CharField(max_length=20, unique=True)
    added = models.JSONField(default=list, blank=True)
    removed = models.JSONField(default=list, blank=True)
    updated_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)


class PhoneHistory(models.Model):
    """Mobile numbers someone used to sign in with before. Kept so the old number is still shown and searchable."""

    user = models.ForeignKey("core.User", on_delete=models.CASCADE, related_name="phone_history")
    phone = models.CharField(max_length=20, db_index=True)
    used_until = models.DateTimeField(auto_now_add=True)
    changed_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-used_until"]


class Passkey(models.Model):
    """Face ID / fingerprint sign-in for clients (WebAuthn passkey). The private key never leaves her phone."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="passkeys")
    credential_id = models.CharField(max_length=512, unique=True, help_text="base64url")
    public_key = models.BinaryField()
    sign_count = models.PositiveBigIntegerField(default=0)
    transports = models.JSONField(default=list, blank=True)
    name = models.CharField(max_length=60, blank=True, help_text="e.g. iPhone, Samsung")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class PushSubscription(models.Model):
    """A phone / browser that agreed to receive notifications (Web Push: Android, iPhone home-screen app, desktop)."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    device = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)


class ApiRequestLog(models.Model):
    """Every API / admin call, by anyone (signed in or not), including reads, refusals and background jobs.
    Rows can't be edited; they can only be removed by the retention job after API_LOG_DAYS (DB trigger)."""

    at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    role = models.CharField(max_length=20, blank=True)
    outlet_id = models.IntegerField(null=True, blank=True, db_index=True)
    method = models.CharField(max_length=8)
    path = models.CharField(max_length=300, db_index=True)
    query = models.JSONField(null=True, blank=True)
    status = models.PositiveSmallIntegerField(default=0)
    ms = models.PositiveIntegerField(default=0)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["user", "-at"]), models.Index(fields=["status", "-at"])]


class StoredFile(models.Model):
    """Uploaded files kept inside the database (product photos, selfies, MC documents) when no S3 bucket is set,
    so they survive every deploy and are shared by all server instances — and are included in database backups."""

    name = models.CharField(max_length=255, unique=True)
    data = models.BinaryField()
    size = models.PositiveIntegerField(default=0)
    content_type = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
