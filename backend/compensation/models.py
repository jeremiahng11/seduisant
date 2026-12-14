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
    effective_from = models.DateField()
    updated_at = models.DateTimeField(auto_now=True)


class PayItem(models.Model):
    """One-off payroll lines, e.g. extra hours converted to payment, bonuses, deductions."""

    staff = models.ForeignKey("people.StaffProfile", on_delete=models.CASCADE, related_name="pay_items")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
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
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("staff", "year", "month")
