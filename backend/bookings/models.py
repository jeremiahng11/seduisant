from decimal import Decimal

from django.db import models


class Appointment(models.Model):
    class Status(models.TextChoices):
        AWAITING_PAYMENT = "AWAITING_PAYMENT", "Awaiting payment"
        CONFIRMED = "CONFIRMED", "Confirmed (paid)"
        CHECKED_IN = "CHECKED_IN", "Checked in"
        AWAITING_CLIENT = "AWAITING_CLIENT", "Done — awaiting client confirmation"
        COMPLETED = "COMPLETED", "Completed & verified"
        FLAGGED = "FLAGGED", "Flagged for review"
        CANCELLED = "CANCELLED", "Cancelled"
        RELEASED = "RELEASED", "Released (unpaid)"
        NO_SHOW = "NO_SHOW", "No-show"

    class Source(models.TextChoices):
        APP = "APP", "Client app"
        STAFF = "STAFF", "Staff"

    ACTIVE = (Status.AWAITING_PAYMENT, Status.CONFIRMED, Status.CHECKED_IN, Status.AWAITING_CLIENT)

    code = models.CharField(max_length=20, unique=True)
    client = models.ForeignKey("people.Client", on_delete=models.PROTECT, related_name="appointments")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="appointments")
    therapist = models.ForeignKey("people.StaffProfile", on_delete=models.PROTECT, related_name="appointments", null=True, blank=True,
                                  help_text="Assigned beautician (the client's choice); empty = pending, assigned later")
    performer = models.ForeignKey("people.StaffProfile", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="performed", help_text="Stand-in if different from therapist")
    room = models.ForeignKey("core.Room", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    start = models.DateTimeField(db_index=True)
    end = models.DateTimeField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AWAITING_PAYMENT, db_index=True)
    source = models.CharField(max_length=5, choices=Source.choices)
    created_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    same_day = models.BooleanField(default=False)
    amount_due = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    payment_due_at = models.DateTimeField(null=True, blank=True, db_index=True)
    staff_reminder_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)
    standin_requested = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start"]
        indexes = [
            models.Index(fields=["outlet", "start"]),
            models.Index(fields=["therapist", "start"]),
            models.Index(fields=["performer", "start"]),
            models.Index(fields=["client", "-start"]),
            models.Index(fields=["status", "payment_due_at"]),
        ]

    @property
    def doer(self):
        return self.performer or self.therapist

    def __str__(self):
        return self.code


class AppointmentItem(models.Model):
    class SPStatus(models.TextChoices):
        PENDING = "PENDING", "Awaiting dual confirmation"
        ELIGIBLE = "ELIGIBLE", "Eligible (both confirmed)"
        REJECTED = "REJECTED", "Not eligible"

    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="items")
    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT, related_name="+")
    package_balance = models.ForeignKey("people.PackageBalance", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+", help_text="Session taken from this package")
    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    service_points = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"))
    sp_status = models.CharField(max_length=10, choices=SPStatus.choices, default=SPStatus.PENDING, db_index=True)
    sp_verified_at = models.DateTimeField(null=True, blank=True)


class TreatmentConfirmation(models.Model):
    """Dual confirmation: beautician confirms, then the client confirms the treatment and session deduction."""

    class Status(models.TextChoices):
        AWAITING_CLIENT = "AWAITING_CLIENT"
        VERIFIED = "VERIFIED"
        DISPUTED = "DISPUTED"
        NO_RESPONSE = "NO_RESPONSE"
        RESOLVED_VERIFIED = "RESOLVED_VERIFIED"
        RESOLVED_REVERSED = "RESOLVED_REVERSED"

    appointment = models.OneToOneField(Appointment, on_delete=models.CASCADE, related_name="confirmation")
    beautician = models.ForeignKey("people.StaffProfile", on_delete=models.PROTECT, related_name="+")
    beautician_confirmed_at = models.DateTimeField()
    summary = models.JSONField(default=dict, help_text="Treatments and session balances shown to the client")
    client_deadline = models.DateTimeField(db_index=True)
    client_confirmed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AWAITING_CLIENT, db_index=True)
    dispute_reason = models.TextField(blank=True)
    disputed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
