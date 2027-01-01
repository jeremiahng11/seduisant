from decimal import Decimal

from django.conf import settings
from django.db import models


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        NEEDS_APPROVAL = "NEEDS_APPROVAL", "Price below minimum — awaiting approval"
        UNPAID = "UNPAID"
        PAID = "PAID"
        VOID = "VOID"

    class Channel(models.TextChoices):
        APP = "APP", "Client app"
        POS = "POS", "Outlet POS"
        ESHOP = "ESHOP", "e-Shop"

    code = models.CharField(max_length=24, unique=True)
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="invoices")
    client = models.ForeignKey("people.Client", null=True, blank=True, on_delete=models.PROTECT, related_name="invoices")
    appointment = models.ForeignKey("bookings.Appointment", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="invoices")
    channel = models.CharField(max_length=5, choices=Channel.choices)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.DRAFT, db_index=True)
    currency = models.CharField(max_length=3, default="MYR")
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    refunded = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"),
                                      help_text="Paid so far (package instalments); equals total once paid")
    created_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True, db_index=True)
    due_date = models.DateField(null=True, blank=True)
    backdated = models.BooleanField(default=False, help_text="Dated in the past by staff (with the outlet PIN) or an admin")
    notes = models.CharField(max_length=500, blank=True, help_text="Shown on the invoice")
    sent_at = models.DateTimeField(null=True, blank=True, help_text="When it was sent to the client's app")
    payment_method = models.CharField(max_length=20, blank=True)
    rounding = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"),
                                   help_text="Cents rounded at payment (e.g. -0.02 for cash); already in the total")
    einvoice = models.ForeignKey("sales.EInvoice", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="invoices", help_text="LHDN e-Invoice this sale is reported in")

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["outlet", "paid_at"])]


class InvoiceLine(models.Model):
    class ItemType(models.TextChoices):
        SERVICE = "SERVICE"
        PACKAGE = "PACKAGE"
        PRODUCT = "PRODUCT"
        CUSTOM = "CUSTOM", "Other charge"

    class PriceStatus(models.TextChoices):
        OK = "OK", "Within approved range"
        PROMO = "PROMO", "Authorised promotional price"
        NEEDS_APPROVAL = "NEEDS_APPROVAL", "Below minimum — awaiting management approval"
        APPROVED = "APPROVED", "Below minimum — approved by management"

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    item_type = models.CharField(max_length=8, choices=ItemType.choices)
    service = models.ForeignKey("catalog.Service", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    package = models.ForeignKey("catalog.Package", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    qty = models.PositiveSmallIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    min_price = models.DecimalField(max_digits=10, decimal_places=2, help_text="Snapshot at time of sale")
    max_price = models.DecimalField(max_digits=10, decimal_places=2)
    list_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                     help_text="Price before discount (the item's maximum price, or the marked-up price) at time of sale")
    marked_up_from = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                         help_text="The item's listed price when staff sold it marked up")
    trial_credit_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="trial_credit_uses",
                                          help_text="The first-trial line whose price was taken off this one")
    trial_credit = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                       help_text="Amount taken off this line for the first trial she paid for")
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    promo_campaign = models.ForeignKey("catalog.PromoCampaign", null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+")
    balance = models.ForeignKey("people.PackageBalance", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="payment_lines", help_text="Payment towards this package's unpaid balance")
    voucher = models.ForeignKey("catalog.DiscountVoucher", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                          help_text="RM off each unit (discount in ringgit or a voucher)")
    product_set = models.ForeignKey("catalog.ProductSet", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                    help_text="This line is one product of a set promo")
    set_group = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Lines of the same set on the invoice")
    combo = models.ForeignKey("catalog.ProductCombo", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                              help_text="Sold as a combo: qty = number of combos, unit_price = combo price")
    price_status = models.CharField(max_length=15, choices=PriceStatus.choices, default=PriceStatus.OK)
    refunded = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    description = models.CharField(max_length=200, blank=True, help_text="For other charges, or a note on the line")

    @property
    def amount(self):
        return self.unit_price * self.qty

    @property
    def usual_price(self):
        """The price before any discount (listed / marked-up price; for a combo, its boxes at full price)."""
        return self.list_price if self.list_price and self.list_price > self.unit_price else self.unit_price

    @property
    def discount_total(self):
        """How much less than the usual price she pays for this line (discounts, vouchers, first-trial credit)."""
        return max(self.usual_price * self.qty - self.amount, Decimal("0"))

    @property
    def units(self):
        """Product units handed over (a combo line counts every box in each combo)."""
        return self.qty * self.combo.units if self.combo_id else self.qty

    @property
    def item(self):
        from types import SimpleNamespace
        return self.service or self.package or self.product or SimpleNamespace(name=self.description or "Other charge", sku="")


class LineCredit(models.Model):
    """Which staff get sales credit for a line (split up to 3 ways)."""

    line = models.ForeignKey(InvoiceLine, on_delete=models.CASCADE, related_name="credits")
    staff = models.ForeignKey("people.StaffProfile", on_delete=models.PROTECT, related_name="credits")
    share = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("100"))

    class Meta:
        indexes = [models.Index(fields=["staff"])]


class PriceOverrideRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        DECLINED = "DECLINED"

    line = models.OneToOneField(InvoiceLine, on_delete=models.CASCADE, related_name="override")
    requested_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    requested_price = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    decided_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Bank(models.Model):
    """Banks staff pick when a client pays by card or cheque. Malaysian banks are listed; more can be added."""
    name = models.CharField(max_length=80, unique=True)
    active = models.BooleanField(default=True)
    sort = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name


class PaymentType(models.Model):
    """The payment options staff choose from (Cash, Credit card, MBB 12MTH, TNGO…), switched on and off by HQ."""

    class Kind(models.TextChoices):
        CASH = "CASH", "Cash"
        CARD = "CARD", "Credit / debit card"
        INSTALMENT = "INSTALMENT", "Card instalment plan"
        EWALLET = "EWALLET", "E-wallet / QR (TNG, MAE, DuitNow QR…)"
        BANK = "BANK", "Bank transfer / online"
        CHEQUE = "CHEQUE", "Cheque"
        BNPL = "BNPL", "Buy now pay later (Atome…)"
        OTHER = "OTHER", "Other (voucher, points…)"

    BASE = {"CASH": "CASH", "CARD": "CARD", "INSTALMENT": "CARD", "EWALLET": "EWALLET", "BANK": "BANK",
            "CHEQUE": "CHEQUE", "BNPL": "BNPL", "OTHER": "OTHER"}

    name = models.CharField(max_length=60, unique=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    active = models.BooleanField(default=True)
    months = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Instalment months, e.g. 12")
    bank = models.ForeignKey(Bank, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             help_text="Bank this option belongs to (e.g. MBB 12MTH → Maybank)")
    sort = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["sort", "name"]

    def __str__(self):
        return self.name

    @property
    def method(self):
        return self.BASE[self.kind]

    @property
    def card_details(self):
        return self.kind in ("CARD", "INSTALMENT")


class Payment(models.Model):
    class Method(models.TextChoices):
        FPX = "FPX"
        CARD = "CARD"
        EWALLET = "EWALLET"
        DUITNOW = "DUITNOW"
        CASH = "CASH"
        BANK = "BANK", "Bank transfer"
        CHEQUE = "CHEQUE", "Cheque"
        BNPL = "BNPL", "Buy now pay later"
        OTHER = "OTHER", "Other"
        WALLET = "WALLET", "Client wallet"
        DEPOSIT = "DEPOSIT", "Deposit used"
        PACKAGE = "PACKAGE", "Package session"

    class CardType(models.TextChoices):
        VISA = "VISA", "Visa"
        MASTER = "MASTER", "Mastercard"
        AMEX = "AMEX", "American Express"
        UNIONPAY = "UNIONPAY", "UnionPay"
        JCB = "JCB", "JCB"
        MYDEBIT = "MYDEBIT", "MyDebit"
        OTHER = "OTHER", "Other"

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="payments")
    method = models.CharField(max_length=8, choices=Method.choices)
    payment_type = models.ForeignKey(PaymentType, null=True, blank=True, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    provider_ref = models.CharField(max_length=80, blank=True, help_text="Trace no. / reference / cheque no.")
    card_type = models.CharField(max_length=10, blank=True, choices=CardType.choices)
    bank = models.ForeignKey(Bank, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    bank_name = models.CharField(max_length=80, blank=True, help_text="As chosen or typed by staff")
    approval_code = models.CharField(max_length=20, blank=True)
    remarks = models.CharField(max_length=200, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    @property
    def label(self):
        return self.payment_type.name if self.payment_type_id else self.get_method_display()


class Refund(models.Model):
    class Method(models.TextChoices):
        WALLET = "WALLET", "Client wallet"
        ORIGINAL = "ORIGINAL", "Original payment method"

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=8, choices=Method.choices)
    reason = models.CharField(max_length=200)
    authorised_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    authorisation = models.CharField(max_length=10, help_text="direct (HQ) or pin")
    is_full = models.BooleanField(default=False)
    provider_ref = models.CharField(max_length=80, blank=True, help_text="Gateway refund id (e.g. Stripe re_…)")
    at = models.DateTimeField(auto_now_add=True)


class RefundLine(models.Model):
    refund = models.ForeignKey(Refund, on_delete=models.CASCADE, related_name="lines")
    line = models.ForeignKey(InvoiceLine, on_delete=models.PROTECT, related_name="refund_lines")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    return_sessions = models.PositiveSmallIntegerField(default=0)
    return_units = models.PositiveIntegerField(default=0, help_text="Product units back in stock / no longer owed")


class ProductOwed(models.Model):
    """Products a client has paid for but not taken home yet. Staff hand them over with a collection."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Waiting for collection"
        COLLECTED = "COLLECTED", "Collected"
        CANCELLED = "CANCELLED", "Cancelled"

    client = models.ForeignKey("people.Client", on_delete=models.CASCADE, related_name="products_owed")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="owed")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(default=0, help_text="Still to collect")
    collected = models.PositiveIntegerField(default=0)
    value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"), help_text="Value of what's owed")
    client_owing = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"),
                                       help_text="Part of this sale the client hasn't paid yet")
    reference = models.CharField(max_length=40, blank=True, help_text="Sales order / invoice number")
    sold_at = models.DateTimeField(null=True, blank=True)
    invoice = models.ForeignKey("sales.Invoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="owed")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    source = models.CharField(max_length=20, default="sale", help_text="sale / migration")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["client", "status"])]


class ProductCollection(models.Model):
    owed = models.ForeignKey(ProductOwed, on_delete=models.CASCADE, related_name="collections")
    quantity = models.PositiveIntegerField()
    by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=200, blank=True)


class ImportJob(models.Model):
    """An upload from the Import Data page, processed by the background worker so large files never time out.
    The uploaded file contents are deleted once the job has finished."""

    class Status(models.TextChoices):
        QUEUED = "QUEUED"
        RUNNING = "RUNNING"
        DONE = "DONE"
        FAILED = "FAILED"

    created_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    dry_run = models.BooleanField(default=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.QUEUED)
    files = models.JSONField(default=list, help_text="[{name, data(base64)}]; emptied when finished")
    filenames = models.JSONField(default=list)
    result = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)


class ImportFile(models.Model):
    """One uploaded file of an ImportJob, kept in the database (not in the job's JSON) so big uploads stay cheap.
    Deleted once the job has finished."""

    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE, related_name="uploads")
    name = models.CharField(max_length=255)
    size = models.PositiveIntegerField(default=0)
    kind = models.CharField(max_length=30, blank=True, help_text="Report type, recognised when uploaded")
    data = models.BinaryField()


class EInvoice(models.Model):
    """A document sent to LHDN MyInvois: an e-Invoice for one sale (the client asked for it, with her tax details)
    or the monthly consolidated e-Invoice for every other sale (buyer = General Public)."""

    class Kind(models.TextChoices):
        INDIVIDUAL = "INDIVIDUAL", "For one client"
        CONSOLIDATED = "CONSOLIDATED", "Monthly consolidated"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Sent — LHDN is checking it"
        VALID = "VALID", "Validated by LHDN"
        INVALID = "INVALID", "Rejected by LHDN validation"
        REJECTED = "REJECTED", "Not accepted"
        CANCELLED = "CANCELLED", "Cancelled"
        FAILED = "FAILED", "Couldn't be sent"

    kind = models.CharField(max_length=12, choices=Kind.choices)
    code = models.CharField(max_length=50, help_text="Our document number (codeNumber)")
    env = models.CharField(max_length=10, default="sandbox")
    version = models.CharField(max_length=4, default="1.0")
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)
    buyer = models.JSONField(default=dict, blank=True, help_text="Buyer's tax details (individual e-Invoices only)")
    total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    line_count = models.PositiveIntegerField(default=0)
    document = models.TextField(blank=True, help_text="The JSON sent to LHDN")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    submission_uid = models.CharField(max_length=40, blank=True)
    uuid = models.CharField(max_length=40, blank=True, db_index=True)
    long_id = models.CharField(max_length=80, blank=True)
    errors = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class OnlinePayment(models.Model):
    """A client paying online through the gateway (Stripe Checkout): one per checkout page opened."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Waiting for the client to pay"
        PAID = "PAID", "Paid"
        EXPIRED = "EXPIRED", "Expired / abandoned"
        FAILED = "FAILED", "Payment failed"
        REFUNDED = "REFUNDED", "Paid but couldn't be applied — refunded"

    provider = models.CharField(max_length=10, default="stripe")
    session_id = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=12, help_text="invoice or appointment")
    object_id = models.PositiveIntegerField()
    code = models.CharField(max_length=40)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="MYR")
    url = models.URLField(max_length=1000, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN, db_index=True)
    payment_intent = models.CharField(max_length=80, blank=True)
    method = models.CharField(max_length=10, blank=True)
    note = models.CharField(max_length=300, blank=True)
    user = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["kind", "object_id"])]


class DepositEntry(models.Model):
    """Every change to a client's deposit balance: paid (+), used on an invoice (-), refunded (-), given back (+)."""
    class Kind(models.TextChoices):
        PAID = "PAID", "Deposit paid"
        USED = "USED", "Used on an invoice"
        REFUNDED = "REFUNDED", "Deposit refunded"
        RETURNED = "RETURNED", "Returned from a refund"

    client = models.ForeignKey("people.Client", on_delete=models.PROTECT, related_name="deposit_entries")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=10, decimal_places=2, help_text="+ adds to her deposit, - takes from it")
    balance_after = models.DecimalField(max_digits=10, decimal_places=2)
    invoice = models.ForeignKey("sales.Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="deposit_entries")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]



class PaymentAmendment(models.Model):
    """A completed payment's method corrected after the fact (e.g. Cash keyed in for a card payment). The invoice
    number, amount and staff commission stay the same; only how it was paid changes."""
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="amendments")
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="payment_amendments")
    before = models.JSONField(help_text="Payment fields before")
    after = models.JSONField(help_text="Payment fields after")
    before_label = models.CharField(max_length=300)
    after_label = models.CharField(max_length=300)
    reason = models.CharField(max_length=300)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]
