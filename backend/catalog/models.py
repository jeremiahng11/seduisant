from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort", "name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class PricedItem(models.Model):
    """Flexible pricing: staff may sell anywhere between min_price and max_price.
    Below min_price needs management approval or an authorised promotion."""

    sku = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    normal_price = models.DecimalField(max_digits=10, decimal_places=2)
    min_price = models.DecimalField(max_digits=10, decimal_places=2)
    max_price = models.DecimalField(max_digits=10, decimal_places=2)
    max_discount = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                       help_text="Most % off the maximum price staff may give on an invoice; "
                                                 "empty = the company limit for this kind of item")
    outlets = models.ManyToManyField("core.Outlet", blank=True, related_name="+",
                                     help_text="Outlets where this item is sold")
    # commission treatment — Rate A/B qualification vs commission amounts
    class CommissionMode(models.TextChoices):
        NORMAL = "NORMAL", "Normal commission (Rate A + Rate B)"
        OWN = "OWN", "Its own commission rate"
        NONE = "NONE", "No commission"

    counts_to_target = models.BooleanField(default=True, help_text="Its sales count towards personal and outlet sales "
                                                                   "targets (Rate A / Rate B qualification)")
    commission_mode = models.CharField(max_length=6, choices=CommissionMode.choices, default=CommissionMode.NORMAL)
    own_commission_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                              help_text="% paid on its sales when it has its own commission rate")
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["name"]

    def clean(self):
        if not (self.min_price <= self.normal_price <= self.max_price):
            raise ValidationError("Normal price must sit between minimum and maximum price")

    def __str__(self):
        return self.name


class Service(PricedItem):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="services")
    duration_min = models.PositiveSmallIntegerField(default=60)
    buffer_min = models.PositiveSmallIntegerField(default=10)
    service_points = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"),
                                         help_text="Service points per completed treatment: RM amount, or % of the price")
    service_points_mode = models.CharField(max_length=3, default="RM", choices=[("RM", "RM per treatment"),
                                                                                ("PCT", "% of the treatment price")])
    room_type = models.CharField(max_length=40, blank=True)
    bookable_in_app = models.BooleanField(default=True)
    one_per_client = models.BooleanField(default=False, help_text="e.g. First Trial")
    is_deposit = models.BooleanField(default=False, help_text="A deposit: staff type the amount; it goes into the "
                                                          "client's deposit balance and is used on a later invoice")
    consent_required = models.BooleanField(default=False)
    description = models.TextField(blank=True)

    def points(self):
        """Service points earned per treatment, in RM."""
        if self.service_points_mode == "PCT":
            return (self.max_price * self.service_points / Decimal("100")).quantize(Decimal("0.01"))
        return self.service_points


class Package(PricedItem):
    """A bundle of treatment sessions, e.g. Diamond Peel × 10."""

    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="packages")
    sessions = models.PositiveSmallIntegerField()
    validity_days = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = no expiry")


class PackageExtra(models.Model):
    """Extra items that come with a package (free treatments, gifts). Created for the client when it's paid."""

    package = models.ForeignKey(Package, on_delete=models.CASCADE, related_name="extras")
    service = models.ForeignKey(Service, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    product = models.ForeignKey("catalog.Product", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveSmallIntegerField(default=1)
    value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"), help_text="Value per unit")


class Product(PricedItem):
    brand = models.CharField(max_length=80, blank=True)
    barcode = models.CharField(max_length=40, blank=True, db_index=True)
    sold_in_eshop = models.BooleanField(default=True)
    is_backbar = models.BooleanField(default=False)


class DiscountVoucher(models.Model):
    """A voucher staff apply on an invoice item, e.g. Birthday voucher RM 80 off, Treatment voucher up to RM 200 off.
    It never takes more off than the item's discount limit (e.g. 35%) unless management allows it."""

    class Scope(models.TextChoices):
        ANY = "ANY", "Any item"
        SERVICE = "SERVICE", "Treatments"
        PACKAGE = "PACKAGE", "Packages"
        PRODUCT = "PRODUCT", "Products"

    name = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=10, decimal_places=2, help_text="RM off")
    up_to = models.BooleanField(default=False, help_text="Staff enter any amount up to this (else exactly this)")
    scope = models.CharField(max_length=8, choices=Scope.choices, default=Scope.ANY)
    is_active = models.BooleanField(default=True)
    starts = models.DateField(null=True, blank=True)
    ends = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def is_live(self, on=None):
        on = on or timezone.localdate()
        return self.is_active and not (self.starts and on < self.starts) and not (self.ends and on > self.ends)


class ProductSet(models.Model):
    """A set promo of different products at one price, e.g. Cleanser + Toner = RM 298, or A + B + C + D = RM 488."""

    name = models.CharField(max_length=120)
    price = models.DecimalField(max_digits=10, decimal_places=2, help_text="Price for the whole set")
    is_active = models.BooleanField(default=True)
    show_in_app = models.BooleanField(default=False)
    starts = models.DateField(null=True, blank=True)
    ends = models.DateField(null=True, blank=True)
    outlets = models.ManyToManyField("core.Outlet", blank=True, related_name="+", help_text="Empty = all outlets")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def is_live(self, outlet_id=None, on=None):
        on = on or timezone.localdate()
        if not self.is_active or (self.starts and on < self.starts) or (self.ends and on > self.ends):
            return False
        if outlet_id is None:
            return True
        ids = [o.pk for o in self.outlets.all()]
        return not ids or outlet_id in ids

    @property
    def worth(self):
        """What the products would cost bought one by one (at their maximum price)."""
        return sum(((i.product.normal_price or i.product.max_price) * i.qty for i in self.items.all()), Decimal("0"))


class ProductSetItem(models.Model):
    set = models.ForeignKey(ProductSet, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    qty = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["pk"]


class ProductCombo(models.Model):
    """A fixed-price bundle of one product, e.g. DH Mask: buy 3 free 2 = 5 boxes for RM 444."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="combos")
    buy_qty = models.PositiveSmallIntegerField(help_text="Paid units")
    free_qty = models.PositiveSmallIntegerField(default=0, help_text="Free units")
    price = models.DecimalField(max_digits=10, decimal_places=2, help_text="Price for the whole combo")
    label = models.CharField(max_length=80, blank=True, help_text="Optional name; default 'Buy 3 free 2'")
    is_active = models.BooleanField(default=True)
    show_in_app = models.BooleanField(default=False)
    starts = models.DateField(null=True, blank=True)
    ends = models.DateField(null=True, blank=True)
    outlets = models.ManyToManyField("core.Outlet", blank=True, related_name="+", help_text="Empty = all outlets")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["product__name", "price"]

    @property
    def units(self):
        return self.buy_qty + self.free_qty

    @property
    def title(self):
        return self.label or (f"Buy {self.buy_qty} free {self.free_qty}" if self.free_qty else f"{self.buy_qty} for")

    def is_live(self, outlet_id=None, on=None):
        on = on or timezone.localdate()
        if not self.is_active or (self.starts and on < self.starts) or (self.ends and on > self.ends):
            return False
        if outlet_id is None:
            return True
        ids = list(self.outlets.values_list("id", flat=True))
        return not ids or outlet_id in ids


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products/")
    sort = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort", "id"]


class Stock(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="stock")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.CASCADE, related_name="stock")
    quantity = models.IntegerField(default=0)
    reorder_level = models.IntegerField(default=5)

    class Meta:
        unique_together = ("product", "outlet")


class StockMovement(models.Model):
    """Every change to an outlet's stock. quantity is signed (+ in, − out); balance is the count after it."""

    class Kind(models.TextChoices):
        IN = "IN", "Stock in (received)"
        OUT = "OUT", "Stock out (returned / written off)"
        TRANSFER_OUT = "TRANSFER_OUT", "Transfer out"
        TRANSFER_IN = "TRANSFER_IN", "Transfer in"
        ADJUST = "ADJUST", "Adjustment (stock count)"
        CONSUME = "CONSUME", "Used in treatments (cabin)"
        SALE = "SALE", "Sold / handed to client"
        OPENING = "OPENING", "Opening balance"
        RETURN = "RETURN", "Returned by client (refund)"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="movements")
    outlet = models.ForeignKey("core.Outlet", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=Kind.choices, db_index=True)
    quantity = models.IntegerField()
    balance = models.IntegerField()
    other_outlet = models.ForeignKey("core.Outlet", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                     help_text="Transfers: where it went to / came from")
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    reference = models.CharField(max_length=60, blank=True, help_text="Supplier DO / invoice no., transfer note…")
    note = models.CharField(max_length=200, blank=True)
    invoice = models.ForeignKey("sales.Invoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by = models.ForeignKey("core.User", null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-at", "-id"]
        indexes = [models.Index(fields=["outlet", "at"]), models.Index(fields=["product", "at"])]


class PromoCampaign(models.Model):
    """An authorised promotion. Promo prices (even below an item's minimum) only apply inside a live campaign."""

    name = models.CharField(max_length=120)
    starts = models.DateField()
    ends = models.DateField()
    outlets = models.ManyToManyField("core.Outlet", blank=True, related_name="+", help_text="Empty = all outlets")
    authorised_by = models.ForeignKey("core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    authorised_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    def is_live(self, outlet_id, on=None):
        on = on or timezone.localdate()
        if not (self.is_active and self.authorised_by_id and self.starts <= on <= self.ends):
            return False
        ids = list(self.outlets.values_list("id", flat=True))
        return not ids or outlet_id in ids


class PromoItem(models.Model):
    campaign = models.ForeignKey(PromoCampaign, on_delete=models.CASCADE, related_name="items")
    service = models.ForeignKey(Service, null=True, blank=True, on_delete=models.CASCADE)
    package = models.ForeignKey(Package, null=True, blank=True, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, null=True, blank=True, on_delete=models.CASCADE)
    promo_price = models.DecimalField(max_digits=10, decimal_places=2)
