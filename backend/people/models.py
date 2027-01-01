from decimal import Decimal

from django.db import models


class CommissionGroup(models.Model):
    name = models.CharField(max_length=80, unique=True)

    def __str__(self):
        return self.name


class StaffProfile(models.Model):
    """Work details for an internal user. Salary lives in compensation.SalaryProfile (owner-only)."""

    user = models.OneToOneField("core.User", on_delete=models.CASCADE, related_name="staff_profile")
    position = models.CharField(max_length=60, blank=True)
    is_beautician = models.BooleanField(default=True, help_text="Performs treatments (also for managers)")
    other_outlets = models.ManyToManyField("core.Outlet", blank=True, related_name="visiting_staff",
                                           help_text="Outlets she also works at (her main outlet is user.outlet)")
    commission_group = models.ForeignKey(CommissionGroup, null=True, blank=True, on_delete=models.SET_NULL,
                                         related_name="members")
    team_leader = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="team")
    is_team_leader = models.BooleanField(default=False)
    tl_override_enabled = models.BooleanField(default=False)
    tl_override_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"),
                                           help_text="% of team sales")
    qualified_services = models.ManyToManyField("catalog.Service", blank=True, related_name="qualified_staff")
    last_day = models.DateField(null=True, blank=True,
                                help_text="Resigned / leaving: last working day. Her login stops the day after; she's "
                                          "still paid for her last month")
    leaving_note = models.CharField(max_length=200, blank=True)
    work_hours = models.JSONField(default=dict, blank=True,
                                  help_text='Her usual week: {"mon": "10:00-19:00", ..., "sun": "OFF"}; used to fill the roster')
    joined = models.DateField(null=True, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=2, default=Decimal("0"))
    client_access = models.CharField(
        max_length=8, blank=True, default="",
        choices=[("", "Company default"), ("OWN", "Own clients only"), ("OUTLET", "Own outlet's clients"),
                 ("ALL", "All clients"), ("NONE", "Can't view clients")],
        help_text="Which clients this person can see (staff without outlet / HQ client access)")

    def __str__(self):
        return self.user.name


class Assignment(models.Model):
    """Permanent transfer, temporary job, or stand-in cover at another outlet."""

    class Kind(models.TextChoices):
        PERMANENT = "PERMANENT"
        TEMPORARY = "TEMPORARY"
        STAND_IN = "STAND_IN"

    staff = models.ForeignKey(StaffProfile, on_delete=models.CASCADE, related_name="assignments")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    outlet = models.ForeignKey("core.Outlet", on_delete=models.CASCADE, related_name="+")
    starts = models.DateField()
    ends = models.DateField(null=True, blank=True)
    covering_for = models.ForeignKey(StaffProfile, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class Shift(models.Model):
    """Duty roster entry (Monday–Sunday grid)."""

    class Kind(models.TextChoices):
        WORK = "WORK"
        OFF = "OFF"
        LEAVE = "LEAVE"
        STAND_IN = "STAND_IN"

    staff = models.ForeignKey(StaffProfile, on_delete=models.CASCADE, related_name="shifts")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.CASCADE, related_name="shifts")
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.WORK)
    start = models.TimeField(null=True, blank=True)
    end = models.TimeField(null=True, blank=True)
    published = models.BooleanField(default=False)
    leave_request = models.ForeignKey("workforce.LeaveRequest", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="roster_days", help_text="Leave shown on this day")
    half = models.CharField(max_length=2, blank=True, help_text="Half-day leave: AM or PM")
    auto = models.BooleanField(default=False, help_text="Filled in from her usual working hours (repeats weekly); "
                                                        "a manager's change makes it a fixed day")

    class Meta:
        unique_together = ("staff", "date")
        indexes = [models.Index(fields=["outlet", "date"])]


class Client(models.Model):
    user = models.OneToOneField("core.User", on_delete=models.CASCADE, related_name="client")
    code = models.CharField(max_length=20, unique=True)
    tier = models.CharField(max_length=20, default="Member")
    home_outlet = models.ForeignKey("core.Outlet", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    tagged_staff = models.ManyToManyField(StaffProfile, blank=True, related_name="tagged_clients",
                                          help_text="Staff this client is tagged to (besides her consultant)")
    consultant = models.ForeignKey(StaffProfile, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="assigned_clients")
    wallet_balance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    deposit_balance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                          help_text="Deposits she paid that haven't been used on an invoice yet")
    # IC / NRIC / passport: kept encrypted; screens show the last 4 characters only
    ic_number_enc = models.TextField(blank=True)
    ic_last4 = models.CharField(max_length=4, blank=True)
    ic_hash = models.CharField(max_length=64, blank=True, db_index=True, help_text="To spot the same IC on two clients")
    referred_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="referrals",
                                    help_text="The client who referred her")
    points = models.IntegerField(default=0)
    skin_notes = models.TextField(blank=True)
    marketing_consent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    # Profile details (also filled when migrating from the previous system)
    membership_no = models.CharField(max_length=30, blank=True, db_index=True)
    salutation = models.CharField(max_length=10, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    nationality = models.CharField(max_length=4, blank=True)
    source = models.CharField(max_length=30, blank=True, help_text="How she found us: Facebook, referral, walk-in...")
    first_visit = models.DateField(null=True, blank=True)
    contact_phone = models.CharField(max_length=20, blank=True,
                                     help_text="Real number when it is shared with another client (no app login)")
    # Carried over from the previous system
    legacy_consultant = models.CharField(max_length=80, blank=True, help_text="Consultant name in the old system")
    legacy_created_at = models.DateTimeField(null=True, blank=True)
    legacy_total_sales = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    legacy_total_paid = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    legacy_voucher_balance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                                 help_text="Credit voucher balance brought over (part of the wallet)")
    legacy_cash_wallet = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                             help_text="Cash wallet balance brought over (part of the wallet)")
    outstanding = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"),
                                      help_text="Amount the client still owes (from the previous system)")
    gender = models.CharField(max_length=10, blank=True)
    legacy_code = models.CharField(max_length=40, blank=True, db_index=True,
                                   help_text="Short code(s) the old system showed with her name, e.g. SNL762")
    legacy_last_visit = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.user.name} ({self.code})"


class PackageBalance(models.Model):
    """Sessions a client owns for a service. Deductions go through SessionLedger."""

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="packages")
    package = models.ForeignKey("catalog.Package", null=True, blank=True, on_delete=models.PROTECT)
    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT, related_name="+")
    sessions_total = models.PositiveSmallIntegerField()
    sessions_left = models.PositiveSmallIntegerField()
    sessions_locked = models.PositiveSmallIntegerField(
        default=0, help_text="Sessions bought but not usable until the client pays the rest (previous system)")
    expires = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=30, default="purchase", help_text="purchase / migration / gift")
    value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                help_text="Value of the sessions still owed (from the previous system)")
    client_owing = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                       help_text="Part of this package the client hasn't paid yet")
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                help_text="Total price of the package (set by staff when it isn't known, e.g. from the old system)")
    reference = models.CharField(max_length=40, blank=True, help_text="Sales order number")
    invoice_line = models.ForeignKey("sales.InvoiceLine", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="balances", help_text="The package sale this came from")
    note = models.CharField(max_length=120, blank=True, help_text="e.g. promotion it was sold under")
    sold_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["client", "service"])]


class SessionLedger(models.Model):
    class Kind(models.TextChoices):
        HELD = "HELD", "Deducted, awaiting client confirmation"
        FINAL = "FINAL", "Confirmed by client"
        REVERSED = "REVERSED", "Returned to client"
        PURCHASE = "PURCHASE"
        ADJUST = "ADJUST"

    balance = models.ForeignKey(PackageBalance, on_delete=models.CASCADE, related_name="ledger")
    delta = models.SmallIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices)
    appointment = models.ForeignKey("bookings.Appointment", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="session_entries")
    at = models.DateTimeField(auto_now_add=True)
    by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")


class LegacyRecord(models.Model):
    """Read-only history carried over from the previous system (sales, payments, treatments, bookings...).
    Re-importing a report replaces all records of its kind (or, for a report of a date range, those in its dates)."""

    class Kind(models.TextChoices):
        SALE = "SALE", "Sale"
        PAYMENT = "PAYMENT", "Payment"
        REDEMPTION = "REDEMPTION", "Redemption"
        TREATMENT = "TREATMENT", "Treatment done"
        APPOINTMENT = "APPOINTMENT", "Appointment"
        MANUAL = "MANUAL", "Manual transaction"
        CROSS_REDEMPTION = "CROSS_REDEMPTION", "Cross-outlet redemption"
        CROSS_INVOICE = "CROSS_INVOICE", "Cross-outlet payment"
        STATEMENT = "STATEMENT", "Statement line"
        WALLET_TOPUP = "WALLET_TOPUP", "Cash wallet top-up"
        WALLET_USE = "WALLET_USE", "Paid from cash wallet"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="legacy_records")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    at = models.DateTimeField(null=True, blank=True)
    outlet = models.CharField(max_length=10, blank=True)
    reference = models.CharField(max_length=40, blank=True)
    description = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    qty = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    staff = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=30, blank=True)
    data = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["client", "kind", "-at"]), models.Index(fields=["kind"])]
        ordering = ["-at"]



class BalanceAdjustment(models.Model):
    """A manual correction to a client's balances (e.g. records missed when migrating from the previous system).
    No invoice: it doesn't touch sales, collections or commission."""

    class Kind(models.TextChoices):
        SESSIONS = "SESSIONS", "Sessions left"
        VALUE = "VALUE", "Treatment balance value"
        NEW = "NEW", "Added treatment / package"
        VOUCHER = "VOUCHER", "Credit voucher balance"
        WALLET = "WALLET", "Wallet balance"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="adjustments")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    balance = models.ForeignKey(PackageBalance, null=True, blank=True, on_delete=models.SET_NULL, related_name="adjustments")
    item = models.CharField(max_length=160, blank=True, help_text="Treatment / package it was for")
    before = models.DecimalField(max_digits=12, decimal_places=2)
    after = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.CharField(max_length=300)
    by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at"]
