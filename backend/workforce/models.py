from decimal import Decimal

from django.db import models


# ---------------- Attendance ----------------
class Device(models.Model):
    """A staff member's registered phone. Clock-in only works from an approved device."""

    user = models.ForeignKey("core.User", on_delete=models.CASCADE, related_name="devices")
    device_hash = models.CharField(max_length=64, db_index=True)
    label = models.CharField(max_length=80, blank=True)
    approved = models.BooleanField(default=False)
    approved_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("user", "device_hash")


class ClockEvent(models.Model):
    class Kind(models.TextChoices):
        IN = "IN"
        OUT = "OUT"
        BREAK_START = "BREAK_START"
        BREAK_END = "BREAK_END"

    class Result(models.TextChoices):
        ACCEPTED = "ACCEPTED"
        BLOCKED = "BLOCKED"
        CORRECTED = "CORRECTED", "Added by approved correction"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="clock_events")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    at = models.DateTimeField(db_index=True, help_text="Server time")
    result = models.CharField(max_length=10, choices=Result.choices)
    checks = models.JSONField(default=dict)
    distance_m = models.IntegerField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    selfie = models.ImageField(upload_to="selfies/%Y/%m/", null=True, blank=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["staff", "at"]), models.Index(fields=["outlet", "at"])]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from core import duty
        duty.forget(self.staff.user_id)        # on / off duty changes straight away


class AttendanceRemark(models.Model):
    """Outlet manager / admin note on a staff member's day, e.g. "came late — took her child to the clinic, agreed".
    Ticking excused means the lateness or early leaving isn't counted against her."""
    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="attendance_remarks")
    date = models.DateField()
    remark = models.CharField(max_length=300)
    excuse_late = models.BooleanField(default=False)
    excuse_early = models.BooleanField(default=False)
    by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("staff", "date")


class AttendanceCorrection(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="corrections")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=12, choices=ClockEvent.Kind.choices)
    at = models.DateTimeField()
    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)


# ---------------- Leave ----------------
LEAVE_ORDER = ["AL", "MC", "HL", "EL", "ML", "PL", "OIL", "UL"]


def leave_type_order():
    from django.db.models import Case, IntegerField, Value, When
    return Case(*[When(code=c, then=Value(i)) for i, c in enumerate(LEAVE_ORDER)], default=Value(50),
                output_field=IntegerField())


class LeaveType(models.Model):
    code = models.CharField(max_length=10, unique=True, help_text="AL, MC, UL, HL, OIL, EL, ML …")
    name = models.CharField(max_length=60)
    paid = models.BooleanField(default=True)
    needs_document = models.BooleanField(default=False)
    default_days = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("0"))
    prorates_commission = models.BooleanField(
        default=False, help_text="Days on this leave reduce commission & service points (UL, MC)")
    carry_forward_days = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("0"))
    notice_days = models.PositiveSmallIntegerField(
        default=0, help_text="Staff must apply at least this many days before the leave starts (0 = any time)")

    def __str__(self):
        return self.name


class LeaveEntitlement(models.Model):
    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="entitlements")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.CASCADE)
    year = models.PositiveSmallIntegerField()
    days = models.DecimalField(max_digits=5, decimal_places=1)
    carried = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("0"))

    class Meta:
        unique_together = ("staff", "leave_type", "year")


class LeaveRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"
        CANCELLED = "CANCELLED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="leave_requests")
    leave_type = models.ForeignKey(LeaveType, on_delete=models.PROTECT)
    starts = models.DateField()
    ends = models.DateField()
    half_day = models.BooleanField(default=False)
    half = models.CharField(max_length=2, blank=True, choices=[("AM", "Morning"), ("PM", "Afternoon")],
                            help_text="Half-day leave: AM or PM")
    days = models.DecimalField(max_digits=5, decimal_places=1)
    reason = models.CharField(max_length=200, blank=True)
    document = models.FileField(upload_to="leave/%Y/%m/", null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["staff", "starts"])]


# ---------------- Extra hours & time-off credit ----------------
class ExtraHoursClaim(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Eligible — awaiting manager approval"
        NEEDS_VERIFICATION = "NEEDS_VERIFICATION", "Appointment cancelled — needs verification"
        INELIGIBLE = "INELIGIBLE"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="extra_hours")
    appointment = models.ForeignKey("bookings.Appointment", on_delete=models.PROTECT, related_name="+")
    date = models.DateField()
    scheduled_start = models.TimeField(null=True, blank=True)
    scheduled_end = models.TimeField(null=True, blank=True)
    clock_in = models.DateTimeField(null=True, blank=True)
    clock_out = models.DateTimeField(null=True, blank=True)
    extra_minutes = models.PositiveIntegerField(default=0, help_text="Verified additional minutes")
    credit_hours = models.DecimalField(max_digits=5, decimal_places=1, default=Decimal("0"))
    status = models.CharField(max_length=20, choices=Status.choices, db_index=True)
    reason = models.CharField(max_length=200, blank=True, help_text="Why ineligible / note")
    note = models.CharField(max_length=200, blank=True)
    decided_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["staff", "appointment"], name="one_claim_per_appointment")]


class TimeOffUse(models.Model):
    class Kind(models.TextChoices):
        EARLY_DEPARTURE = "EARLY_DEPARTURE"
        LATE_ARRIVAL = "LATE_ARRIVAL"
        PARTIAL_OFF = "PARTIAL_OFF"

    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="time_off_uses")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    date = models.DateField()
    hours = models.DecimalField(max_digits=4, decimal_places=1)
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TimeCreditEntry(models.Model):
    """Ledger of extra-hours credit. Balance = sum(hours)."""

    class Kind(models.TextChoices):
        EARNED = "EARNED"
        USED = "USED"
        CONVERTED_PAY = "CONVERTED_PAY", "Converted to payment"
        ADJUST = "ADJUST"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="time_credits")
    kind = models.CharField(max_length=14, choices=Kind.choices)
    hours = models.DecimalField(max_digits=5, decimal_places=1, help_text="+ earned, − used/converted")
    claim = models.ForeignKey(ExtraHoursClaim, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    use = models.ForeignKey(TimeOffUse, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)
    by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")


class ExtraHoursPermission(models.Model):
    """HR-Admin-only setting. Never exposed to employees."""

    class Mode(models.TextChoices):
        TIME_OFF_ONLY = "TIME_OFF_ONLY", "Time-off credit only"
        TIME_OFF_OR_PAY = "TIME_OFF_OR_PAY", "Time-off credit or monetary payment"

    staff = models.OneToOneField("people.StaffProfile", on_delete=models.CASCADE, related_name="extra_hours_permission")
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.TIME_OFF_ONLY)
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True,
                                      help_text="Payment rate when converting to money")
    updated_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
