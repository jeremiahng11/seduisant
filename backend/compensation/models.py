"""Commission rules (non-confidential rates) and payroll (confidential, Owner-only by default)."""
from decimal import Decimal

from django.db import models


class CommissionRule(models.Model):
    """Rate resolution: individual > group > standard; an item-specific rule beats a catch-all."""

    class Scope(models.TextChoices):
        STANDARD = "STANDARD"
        GROUP = "GROUP"
        INDIVIDUAL = "INDIVIDUAL"

    class ItemType(models.TextChoices):
        ANY = "ANY"
        SERVICE = "SERVICE"
        PACKAGE = "PACKAGE"
        PRODUCT = "PRODUCT"

    scope = models.CharField(max_length=10, choices=Scope.choices)
    item_type = models.CharField(max_length=8, choices=ItemType.choices, default=ItemType.ANY)
    service = models.ForeignKey("catalog.Service", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    package = models.ForeignKey("catalog.Package", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    group = models.ForeignKey("people.CommissionGroup", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    staff = models.ForeignKey("people.StaffProfile", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    rate_percent = models.DecimalField(max_digits=5, decimal_places=2)
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class MonthlyTarget(models.Model):
    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="targets")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        unique_together = ("staff", "year", "month")


def _default_tiers():
    return [{"from": "18000", "to": "20000", "rate": "1"}, {"from": "20000", "to": "22000", "rate": "1.5"},
            {"from": "22000", "to": "25000", "rate": "1.8"}]


class CommissionPlan(models.Model):
    """Sales-target commission. Rate A (basic): below her personal target, sales × rate_below; reaching it,
    target × rate_achieved. Rate B (extra sales bonus): (sales − target) × the rate of the tier her total sales fall
    in (above the last tier, the last tier's rate). staff=None is the standard plan; a staff plan overrides it."""

    staff = models.OneToOneField("people.StaffProfile", null=True, blank=True, on_delete=models.CASCADE,
                                 related_name="commission_plan")
    active = models.BooleanField(default=True)
    rate_below = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("2.5"),
                                     help_text="Rate A % when below the personal sales target (on all sales)")
    rate_achieved = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("5"),
                                        help_text="Rate A % when the target is reached (on the target amount)")
    tiers = models.JSONField(default=_default_tiers, blank=True,
                             help_text='Rate B: [{"from": "18000", "to": "20000", "rate": "1"}, ...] on sales above target')
    default_target = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                         help_text="Used when no monthly target is set for her")
    sp_below = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("2.5"),
                                   help_text="% of normal service points when below target (100% when reached)")
    updated_at = models.DateTimeField(auto_now=True)


class CommissionStatement(models.Model):
    """Computed monthly result. Amount fields are confidential (payroll.view)."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        APPROVED = "APPROVED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="statements")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    monthly_sales = models.DecimalField(max_digits=12, decimal_places=2)
    target = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    target_achieved = models.BooleanField()
    applicable_factor = models.DecimalField(max_digits=4, decimal_places=2)
    total_days = models.PositiveSmallIntegerField()
    prorate_days = models.DecimalField(max_digits=5, decimal_places=1, help_text="UL / MC days")
    actual_days = models.DecimalField(max_digits=5, decimal_places=1)
    normal_commission = models.DecimalField(max_digits=12, decimal_places=2)
    commission = models.DecimalField(max_digits=12, decimal_places=2)
    normal_service_points = models.DecimalField(max_digits=10, decimal_places=2)
    service_points = models.DecimalField(max_digits=10, decimal_places=2)
    tl_override = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    commission_a = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text="Rate A, basic")
    commission_b = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text="Rate B, extra sales bonus")
    salon_sales = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                      help_text="Commissionable salon sales (Rate A / B applied to this)")
    independent_sales = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    independent_commission = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"),
                                                 help_text="Items with their own commission rate")
    breakdown = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("staff", "year", "month")


class SalaryProfile(models.Model):
    """CONFIDENTIAL. Visible only with payroll.view (Owner by default; never Accounts)."""

    staff = models.OneToOneField("people.StaffProfile", on_delete=models.CASCADE, related_name="salary")
    basic_salary = models.DecimalField(max_digits=10, decimal_places=2)
    fixed_allowance = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    epf_no = models.CharField(max_length=30, blank=True)
    socso_no = models.CharField(max_length=30, blank=True)
    tax_no = models.CharField(max_length=30, blank=True)
    bank_name = models.CharField(max_length=60, blank=True)
    bank_account_last4 = models.CharField(max_length=4, blank=True)
    # statutory contributions (see compensation/statutory.py)
    class Residency(models.TextChoices):
        MY = "MY", "Malaysian"
        PR = "PR", "Permanent resident"
        FOREIGN = "FOREIGN", "Foreign worker"

    residency = models.CharField(max_length=8, choices=Residency.choices, default=Residency.MY)
    date_of_birth = models.DateField(null=True, blank=True, help_text="Sets the EPF / SOCSO rates from age 60")
    socso_first_insured_55_plus = models.BooleanField(
        default=False, help_text="First insured at 55 or older: SOCSO Second Category (employer only)")
    skbbk_opted_out = models.BooleanField(default=False, help_text="Opted out of LINDUNG 24 Jam (SKBBK)")
    eis_exempt = models.BooleanField(default=False, help_text="e.g. aged 57+ and never contributed to EIS before 57")
    pcb_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                      help_text="Monthly tax deduction (PCB / MTD) from LHDN's calculator")
    class IdType(models.TextChoices):
        NRIC = "NRIC", "MyKad (new IC)"
        PASSPORT = "PASSPORT", "Passport"

    # Only for the EPF / PERKESO / LHDN upload files. Stored encrypted; the screens show the last 4 digits only.
    id_type = models.CharField(max_length=10, choices=IdType.choices, default=IdType.NRIC)
    id_number_enc = models.TextField(blank=True)
    id_country = models.CharField(max_length=2, blank=True, help_text="Passport country, 2 letters (ID, BD, NP...)")
    effective_from = models.DateField()
    updated_at = models.DateTimeField(auto_now=True)


class PayItem(models.Model):
    """One-off payroll lines, e.g. extra hours converted to payment, bonuses, deductions."""

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="pay_items")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    class Kind(models.TextChoices):
        ALLOWANCE = "ALLOWANCE", "Allowance / incentive"     # EPF, SOCSO, EIS
        BONUS = "BONUS", "Bonus"                             # EPF only
        COMMISSION = "COMMISSION", "Commission"              # EPF, SOCSO, EIS
        OVERTIME = "OVERTIME", "Overtime / extra hours"      # SOCSO, EIS (not EPF)
        REIMBURSEMENT = "REIMBURSEMENT", "Claim / reimbursement"   # no contributions
        UNPAID_LEAVE = "UNPAID_LEAVE", "Unpaid leave"        # reduces wages (enter as a positive amount)
        DEDUCTION = "DEDUCTION", "Other deduction"           # taken from net pay (advance, loan...)

    kind = models.CharField(max_length=14, choices=Kind.choices, default=Kind.ALLOWANCE)
    label = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    created_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class Payslip(models.Model):
    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="payslips")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    lines = models.JSONField(default=dict)
    gross = models.DecimalField(max_digits=12, decimal_places=2)
    deductions = models.DecimalField(max_digits=12, decimal_places=2)
    net = models.DecimalField(max_digits=12, decimal_places=2)
    statutory = models.JSONField(default=dict, blank=True, help_text="EPF / SOCSO / SKBBK / EIS / PCB / HRD amounts")
    employer_cost = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    generated_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_on = models.DateField(null=True, blank=True, help_text="Date the salary reached the staff member")
    paid_method = models.CharField(max_length=20, blank=True, help_text="BANK / CASH / CHEQUE")
    paid_ref = models.CharField(max_length=80, blank=True, help_text="Bank batch or transfer reference")
    paid_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = ("staff", "year", "month")



class ManagerCommission(models.Model):
    """A manager's outlet commission, separate from her personal sales commission and service points.
    Type A: outlet sales × rate. Type B: (outlet sales − her own sales at the outlet) × rate. The rate is the tier
    her outlet's achievement (% of the outlet target) falls in; with no matching tier, the base rate."""

    class Kind(models.TextChoices):
        A = "A", "Type A – total outlet sales"
        B = "B", "Type B – outlet sales excluding her personal sales"

    staff = models.OneToOneField("people.StaffProfile", on_delete=models.CASCADE, related_name="manager_commission")
    active = models.BooleanField(default=True)
    kind = models.CharField(max_length=1, choices=Kind.choices, default=Kind.A)
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="+")
    target = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text="Outlet sales target / month")
    rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"),
                               help_text="% used when no achievement tier applies (or none are set)")
    tiers = models.JSONField(default=list, blank=True,
                             help_text='[{"from": "80", "to": "100", "rate": "0.5"}, ...] — % of the outlet target achieved')
    updated_at = models.DateTimeField(auto_now=True)


class ManagerCommissionStatement(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        APPROVED = "APPROVED"

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="manager_statements")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=1)
    outlet_sales = models.DecimalField(max_digits=14, decimal_places=2, help_text="Valid sales (set achievement)")
    salon_sales = models.DecimalField(max_digits=14, decimal_places=2, null=True, help_text="Normal-commission sales")
    personal_sales = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    base = models.DecimalField(max_digits=14, decimal_places=2, help_text="Sales the rate is applied to")
    target = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    achievement = models.DecimalField(max_digits=7, decimal_places=2, null=True, help_text="% of target")
    rate = models.DecimalField(max_digits=5, decimal_places=2)
    commission = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("staff", "year", "month")
