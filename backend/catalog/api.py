from django.db.models import Q
from django.utils import timezone
from core import conf
from rest_framework import serializers, viewsets
from decimal import Decimal

from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from catalog.models import Category, Package, Product, ProductCombo, PromoCampaign, PromoItem, Service, Stock
from core import audit
from core.errors import BusinessError
from core.cache import PublicCacheMixin, bump
from core.permissions import HasCap

PRICE_FIELDS = ["normal_price", "min_price", "max_price", "max_discount"]
KIND_OF = {"Service": "SERVICE", "Package": "PACKAGE", "Product": "PRODUCT"}


class PricedSerializer(serializers.ModelSerializer):
    def to_representation(self, obj):
        from sales import discount as disc
        d = super().to_representation(obj)
        d["discount_cap"] = disc.fmt(disc.cap_for(KIND_OF.get(obj.__class__.__name__, "SERVICE"), obj))
        req = self.context.get("request")
        if not disc.sees_full_prices(getattr(req, "user", None)):
            d.pop("min_price", None)
            d.pop("normal_price", None)
        return d

    def validate_max_discount(self, v):
        if v is not None and not (0 <= v <= 100):
            raise serializers.ValidationError("Enter a % from 0 to 100, or leave it empty for the company limit")
        return v

    def validate(self, data):
        mode = data.get("service_points_mode", getattr(self.instance, "service_points_mode", "RM"))
        pts = data.get("service_points", getattr(self.instance, "service_points", 0))
        if mode == "PCT" and pts is not None and not (0 <= pts <= 100):
            raise serializers.ValidationError({"service_points": "A percentage must be from 0 to 100"})
        # commission treatment is a commission-rules decision, not a catalogue one
        com = ("counts_to_target", "commission_mode", "own_commission_rate")
        changed = [f for f in com if f in data and (self.instance is None and data[f] not in (True, "NORMAL", None)
                                                     or self.instance is not None and data[f] != getattr(self.instance, f))]
        user = getattr(self.context.get("request"), "user", None)
        if changed and not (user and user.has_cap("commission.rules")):
            raise serializers.ValidationError({changed[0]: "Only staff who manage commission rules can change this"})
        cm = data.get("commission_mode", getattr(self.instance, "commission_mode", "NORMAL"))
        own = data.get("own_commission_rate", getattr(self.instance, "own_commission_rate", None))
        if cm == "OWN" and (own is None or not (0 <= own <= 100)):
            raise serializers.ValidationError({"own_commission_rate": "Enter its own commission rate (0–100%)"})
        mn = data.get("min_price", getattr(self.instance, "min_price", None))
        mx = data.get("max_price", getattr(self.instance, "max_price", None))
        nm = data.get("normal_price", getattr(self.instance, "normal_price", None))
        if None not in (mn, mx, nm) and not (mn <= nm <= mx):
            raise serializers.ValidationError("Normal price must be between the minimum and maximum price")
        return data

    @staticmethod
    def _snapshot(obj):
        snap = {f: str(getattr(obj, f)) for f in PRICE_FIELDS}
        snap["is_active"] = obj.is_active
        snap["outlets"] = sorted(obj.outlets.values_list("code", flat=True))
        return snap

    def create(self, data):
        obj = super().create(data)
        audit.log("catalog.create", entity=obj.__class__.__name__, entity_id=obj.pk,
                  after={"sku": obj.sku, "name": obj.name} | self._snapshot(obj))
        bump("catalog")
        return obj

    def update(self, obj, data):
        before = self._snapshot(obj)
        obj = super().update(obj, data)
        after = self._snapshot(obj)
        if before != after:
            action = "catalog.price_change" if any(before[f] != after[f] for f in PRICE_FIELDS) else "catalog.change"
            audit.log(action, entity=obj.__class__.__name__, entity_id=obj.pk, before=before, after=after)
        bump("catalog")
        return obj


@api_view(["GET", "PUT"])
@permission_classes([HasCap.of("catalog.manage")])
def discount_limits(request):
    """Company-wide most % off the maximum price staff may give, per kind (an item's own limit overrides it)."""
    from django.core.cache import cache

    from core.models import SystemSetting
    from sales import discount as disc
    if request.method == "PUT":
        before = {k: disc.fmt(disc.company_cap(k)) for k in disc.KINDS}
        for k in disc.KINDS:
            if k in request.data:
                try:
                    v = Decimal(str(request.data[k]))
                except Exception:
                    raise BusinessError("bad_discount", "Enter each limit as a % from 0 to 100")
                if not (0 <= v <= 100):
                    raise BusinessError("bad_discount", "Enter each limit as a % from 0 to 100")
                SystemSetting.objects.update_or_create(key=f"MAX_DISCOUNT_{k}", defaults={"value": disc.fmt(v)})
                cache.delete(f"setting:MAX_DISCOUNT_{k}")
        after = {k: disc.fmt(disc.company_cap(k)) for k in disc.KINDS}
        audit.log("pricing.discount_limits", actor=request.user, before=before, after=after)
        bump("catalog")
    return Response({"rule": disc.rule(), **{k: disc.fmt(disc.company_cap(k)) for k in disc.KINDS}})


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = "__all__"


class ServiceSerializer(PricedSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Service
        fields = "__all__"


class PackageSerializer(PricedSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)

    class Meta:
        model = Package
        fields = "__all__"


def _images(p):
    return [{"id": i.pk, "url": i.image.url} for i in p.images.all()]


class ComboSerializer(serializers.ModelSerializer):
    title = serializers.CharField(read_only=True)
    units = serializers.IntegerField(read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    live = serializers.SerializerMethodField()

    class Meta:
        model = ProductCombo
        fields = ["id", "product", "product_name", "buy_qty", "free_qty", "price", "label", "title", "units", "is_active",
                  "show_in_app", "starts", "ends", "outlets", "live"]

    def get_live(self, c):
        return c.is_live()

    def validate(self, d):
        buy = d.get("buy_qty", getattr(self.instance, "buy_qty", 0))
        if not buy or buy < 1:
            raise serializers.ValidationError({"buy_qty": "At least 1 paid unit"})
        if d.get("price", getattr(self.instance, "price", 0)) <= 0:
            raise serializers.ValidationError({"price": "The combo price must be above zero"})
        s, e = d.get("starts", getattr(self.instance, "starts", None)), d.get("ends", getattr(self.instance, "ends", None))
        if s and e and e < s:
            raise serializers.ValidationError({"ends": "Ends before it starts"})
        return d


def _live_combos(p, app=False):
    out = []
    for c in p.combos.all():
        if c.is_live() and (c.show_in_app or not app):
            out.append({"id": c.id, "title": c.title, "buy_qty": c.buy_qty, "free_qty": c.free_qty, "units": c.units,
                        "price": str(c.price), "outlets": [o.pk for o in c.outlets.all()]})
    return out


class ProductSerializer(PricedSerializer):
    images = serializers.SerializerMethodField()
    combos = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = "__all__"

    def get_images(self, p):
        return _images(p)

    def get_combos(self, p):
        return _live_combos(p)


class PublicServiceSerializer(serializers.ModelSerializer):
    """What clients see: the normal price only — never the internal min/max range."""

    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Service
        fields = ["id", "name", "category", "category_name", "duration_min", "normal_price", "description",
                  "outlets", "consent_required", "one_per_client"]


class PublicPackageSerializer(serializers.ModelSerializer):
    """What clients see of a package: normal price, sessions and what comes with it — never the price range."""
    service_name = serializers.CharField(source="service.name", read_only=True)
    includes = serializers.SerializerMethodField()

    class Meta:
        model = Package
        fields = ["id", "name", "service", "service_name", "sessions", "validity_days", "normal_price", "outlets", "includes"]

    def get_includes(self, p):
        return [f"{e.quantity}× {(e.service or e.product).name}" for e in p.extras.all() if (e.service_id or e.product_id)]


class PublicProductSerializer(serializers.ModelSerializer):
    """Clients see products to browse; prices (and combo offers) only when APP_PRODUCT_PRICES is on."""
    images = serializers.SerializerMethodField()
    combos = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = ["id", "name", "brand", "normal_price", "outlets", "images", "combos"]

    def get_fields(self):
        f = super().get_fields()
        if not conf.get("APP_PRODUCT_PRICES"):
            f.pop("normal_price", None)
            f.pop("combos", None)
        return f

    def get_images(self, p):
        return _images(p)

    def get_combos(self, p):
        return _live_combos(p, app=True)


class CatalogViewSet(PublicCacheMixin, viewsets.ModelViewSet):
    public_serializer = None
    filterset_fields = ["is_active"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [AllowAny()]
        return [HasCap.of("catalog.manage")()]

    @action(detail=False, methods=["post"], url_path="switch", permission_classes=[HasCap.of("catalog.manage")])
    def switch(self, request):
        """Switch many items on or off at once. ids: [...] (or all_off=true to switch on everything switched off)."""
        on = bool(request.data.get("on", True))
        qs = self.queryset.model.objects.all()
        if request.data.get("all_off") and on:
            qs = qs.filter(is_active=False)
        else:
            qs = qs.filter(pk__in=[int(i) for i in (request.data.get("ids") or [])])
        ids = list(qs.exclude(is_active=on).values_list("pk", flat=True))
        n = self.queryset.model.objects.filter(pk__in=ids).update(is_active=on)
        bump(self.cache_ns)
        audit.log("catalog.switch", actor=request.user, entity=self.queryset.model.__name__,
                  after={"on": on, "changed": n, "ids": ids[:500]})
        return Response({"changed": n})

    def get_serializer_class(self):
        u = self.request.user
        if self.public_serializer and not (u.is_authenticated and u.is_internal):
            return self.public_serializer
        return self.serializer_class

    def get_queryset(self):
        qs = self.queryset.prefetch_related("outlets")
        u = self.request.user
        if not (u.is_authenticated and u.has_cap("catalog.manage")):
            qs = qs.filter(is_active=True)
        outlet = self.request.query_params.get("outlet")
        if outlet:
            qs = qs.filter(outlets=outlet)
        q = self.request.query_params.get("q")
        if q and hasattr(self.queryset.model, "sku"):
            qs = qs.filter(Q(name__icontains=q) | Q(sku__icontains=q))
        return qs


class CategoryViewSet(CatalogViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    filterset_fields = []

    def get_queryset(self):
        return Category.objects.all()


class ServiceViewSet(CatalogViewSet):
    queryset = Service.objects.select_related("category")
    serializer_class = ServiceSerializer
    public_serializer = PublicServiceSerializer
    filterset_fields = ["is_active", "category", "bookable_in_app"]

    def _public(self, request):
        # Per-client answers must never be cached and shared between clients.
        return super()._public(request) and not conf.get("CLIENT_BOOK_OWNED_ONLY")

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not (u.is_authenticated and u.is_internal):
            if conf.get("CLIENT_BOOK_OWNED_ONLY"):
                # Clients only see the treatments they own (sessions sold to them by staff).
                client = getattr(u, "client", None) if u.is_authenticated else None
                if client is None:
                    return qs.none()
                return qs.filter(pk__in=client.packages.filter(sessions_left__gt=0).values("service_id"))
            qs = qs.filter(bookable_in_app=True)
        return qs


class PackageViewSet(CatalogViewSet):
    queryset = Package.objects.select_related("service").prefetch_related("extras__service", "extras__product")
    serializer_class = PackageSerializer
    public_serializer = PublicPackageSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not (u.is_authenticated and u.is_internal) and conf.get("CLIENT_BOOK_OWNED_ONLY"):
            return qs.none()           # packages are sold by staff, not shown to clients
        return qs


MAX_IMAGES = 6
MAX_UPLOAD_MB = 15


def _prepare_image(f):
    """Any phone photo → upright JPEG, at most 1600 px, ~100–300 KB."""
    import io
    import uuid
    from django.core.files.base import ContentFile
    from PIL import Image, ImageOps, UnidentifiedImageError
    if f.size > MAX_UPLOAD_MB * 1024 * 1024:
        raise BusinessError("image_too_big", f"Photos up to {MAX_UPLOAD_MB} MB")
    try:
        im = Image.open(f)
        im = ImageOps.exif_transpose(im)
    except (UnidentifiedImageError, OSError):
        raise BusinessError("not_an_image", "That file isn't a photo (use JPG, PNG, WebP or HEIC saved as JPG)")
    if im.mode not in ("RGB", "L"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
        im = bg
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85, optimize=True, progressive=True)
    c = ContentFile(out.getvalue(), name=f"{uuid.uuid4().hex}.jpg")
    c.content_type = "image/jpeg"
    return c


class ProductViewSet(CatalogViewSet):
    queryset = Product.objects.prefetch_related("images", "combos__outlets")
    serializer_class = ProductSerializer
    public_serializer = PublicProductSerializer
    filterset_fields = ["is_active", "sold_in_eshop", "is_backbar"]

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not (u.is_authenticated and u.is_internal):
            qs = qs.filter(sold_in_eshop=True, is_backbar=False, normal_price__gt=0)   # only priced products
        return qs

    @action(detail=True, methods=["post"], url_path="images", permission_classes=[HasCap.of("catalog.manage")])
    def add_image(self, request, pk=None):
        from catalog.models import ProductImage
        p = self.get_object()
        files = request.FILES.getlist("image") or request.FILES.getlist("images")
        if not files:
            raise BusinessError("no_image", "Choose a photo")
        if p.images.count() + len(files) > MAX_IMAGES:
            raise BusinessError("too_many_images", f"Up to {MAX_IMAGES} photos per product")
        start = (p.images.order_by("-sort").values_list("sort", flat=True).first() or 0) + 1
        made = []
        for k, f in enumerate(files):
            img = ProductImage(product=p, sort=start + k)
            prepared = _prepare_image(f)
            img.image.save(prepared.name, prepared, save=True)
            made.append(img.pk)
        bump(self.cache_ns)
        audit.log("product.image_added", actor=request.user, entity="Product", entity_id=p.pk,
                  after={"product": p.name, "images": made})
        return Response({"images": _images(Product.objects.prefetch_related("images").get(pk=p.pk))}, status=201)

    @action(detail=True, methods=["delete"], url_path=r"images/(?P<image_id>\d+)", permission_classes=[HasCap.of("catalog.manage")])
    def remove_image(self, request, pk=None, image_id=None):
        p = self.get_object()
        img = p.images.filter(pk=image_id).first()
        if not img:
            raise BusinessError("not_found", "Photo not found", 404)
        img.image.delete(save=False)
        img.delete()
        bump(self.cache_ns)
        audit.log("product.image_removed", actor=request.user, entity="Product", entity_id=p.pk,
                  after={"product": p.name, "image": int(image_id)})
        return Response({"images": _images(Product.objects.prefetch_related("images").get(pk=p.pk))})

    @action(detail=True, methods=["post"], url_path="images/first", permission_classes=[HasCap.of("catalog.manage")])
    def first_image(self, request, pk=None):
        """Make one photo the main photo (shown first in the app)."""
        p = self.get_object()
        target = p.images.filter(pk=request.data.get("image")).first()
        if not target:
            raise BusinessError("not_found", "Photo not found", 404)
        for k, im in enumerate([target] + [i for i in p.images.all() if i.pk != target.pk]):
            if im.sort != k:
                type(im).objects.filter(pk=im.pk).update(sort=k)
        bump(self.cache_ns)
        return Response({"images": _images(Product.objects.prefetch_related("images").get(pk=p.pk))})

    @action(detail=False, methods=["post"], url_path="app-shop", permission_classes=[HasCap.of("catalog.manage")])
    def app_shop(self, request):
        """Show or hide products in the client app shop in one go. ids: [..] or all=true (every active retail product)."""
        on = bool(request.data.get("on", True))
        qs = Product.objects.filter(is_backbar=False)
        if request.data.get("all"):
            qs = qs.filter(is_active=True)
        else:
            qs = qs.filter(pk__in=[int(i) for i in (request.data.get("ids") or [])])
        if on:
            qs = qs.filter(normal_price__gt=0)          # free gifts (price 0) are never sold in the shop
        n = qs.exclude(sold_in_eshop=on).update(sold_in_eshop=on)
        bump(self.cache_ns)
        audit.log("catalog.app_shop", actor=request.user, entity="Product", after={"on": on, "changed": n,
                                                                                    "all": bool(request.data.get("all"))})
        return Response({"changed": n})

    @action(detail=False, methods=["get"], permission_classes=[HasCap.of("reports.outlet", "reports.group", "catalog.manage")])
    def stock(self, request):
        qs = Stock.objects.select_related("product", "outlet")
        u = request.user
        if not (u.has_cap("reports.group") or u.has_cap("catalog.manage")):
            qs = qs.filter(outlet_id=u.outlet_id)
        return Response([{"product": s.product.name, "outlet": s.outlet.name, "quantity": s.quantity,
                          "low": s.quantity <= s.reorder_level} for s in qs])


class PromoItemSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    kind = serializers.SerializerMethodField()
    max_price = serializers.SerializerMethodField()

    class Meta:
        model = PromoItem
        exclude = ["campaign"]

    def _it(self, i):
        return i.service or i.package or i.product

    def get_name(self, i):
        return getattr(self._it(i), "name", "")

    def get_kind(self, i):
        return "SERVICE" if i.service_id else "PACKAGE" if i.package_id else "PRODUCT"

    def get_max_price(self, i):
        it = self._it(i)
        return str(it.max_price) if it else None

    def validate(self, d):
        if sum(1 for k in ("service", "package", "product") if d.get(k)) != 1:
            raise serializers.ValidationError("Each promotion item is one treatment, package or product")
        if d.get("promo_price") is None or d["promo_price"] <= 0:
            raise serializers.ValidationError({"promo_price": "Enter the promotional price"})
        return d


class PromoSerializer(serializers.ModelSerializer):
    items = PromoItemSerializer(many=True)
    live = serializers.SerializerMethodField()

    class Meta:
        model = PromoCampaign
        fields = ["id", "name", "starts", "ends", "outlets", "authorised_by", "authorised_at", "is_active", "items", "live"]
        read_only_fields = ["authorised_by", "authorised_at"]

    def get_live(self, c):
        return bool(c.authorised_by_id and c.is_active and c.starts <= timezone.localdate() <= c.ends)

    def validate(self, d):
        s, e = d.get("starts", getattr(self.instance, "starts", None)), d.get("ends", getattr(self.instance, "ends", None))
        if s and e and e < s:
            raise serializers.ValidationError({"ends": "Ends before it starts"})
        if "items" in d and not d["items"]:
            raise serializers.ValidationError({"items": "Add at least one item"})
        return d

    def update(self, c, data):
        items = data.pop("items", None)
        outlets = data.pop("outlets", None)
        for k, v in data.items():
            setattr(c, k, v)
        c.authorised_by, c.authorised_at = None, None      # a changed campaign must be authorised again
        c.save()
        if outlets is not None:
            c.outlets.set(outlets)
        if items is not None:
            c.items.all().delete()
            for it in items:
                PromoItem.objects.create(campaign=c, **it)
        return c

    def create(self, data):
        items = data.pop("items")
        outlets = data.pop("outlets", [])
        c = PromoCampaign.objects.create(**data)
        c.outlets.set(outlets)
        for it in items:
            PromoItem.objects.create(campaign=c, **it)
        return c


class PromoViewSet(viewsets.ModelViewSet):
    queryset = PromoCampaign.objects.prefetch_related("items", "outlets")
    serializer_class = PromoSerializer

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasCap.of("sales.pos", "promo.manage")()]
        return [HasCap.of("promo.manage")()]

    def perform_create(self, ser):
        c = ser.save()
        audit.log("promo.create", entity="PromoCampaign", entity_id=c.pk, after=ser.data)

    def perform_update(self, ser):
        before = PromoSerializer(ser.instance).data
        c = ser.save()
        audit.log("promo.update", entity="PromoCampaign", entity_id=c.pk, before=before, after=PromoSerializer(c).data)

    def perform_destroy(self, c):
        from sales.models import InvoiceLine
        before = PromoSerializer(c).data
        if InvoiceLine.objects.filter(promo_campaign=c).exists():
            c.is_active = False
            c.save(update_fields=["is_active"])
            audit.log("promo.switch_off", entity="PromoCampaign", entity_id=c.pk, before=before)
        else:
            c.delete()
            audit.log("promo.delete", entity="PromoCampaign", entity_id=before["id"], before=before)

    @action(detail=True, methods=["post"])
    def authorise(self, request, pk=None):
        c = self.get_object()
        c.authorised_by, c.authorised_at = request.user, timezone.now()
        c.save(update_fields=["authorised_by", "authorised_at"])
        audit.log("promo.authorise", entity="PromoCampaign", entity_id=c.pk, after={"name": c.name})
        return Response(PromoSerializer(c).data)


class ProductComboViewSet(viewsets.ModelViewSet):
    """Combo prices for products (e.g. buy 3 free 2 for RM 444). Staff can read; HQ / catalogue managers set them."""
    serializer_class = ComboSerializer
    filterset_fields = ["product", "is_active"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasCap.of("invoices.create", "sales.pos", "catalog.manage")()]
        return [HasCap.of("catalog.manage")()]

    def get_queryset(self):
        return ProductCombo.objects.select_related("product").prefetch_related("outlets")

    def perform_create(self, ser):
        c = ser.save()
        bump("catalog")
        audit.log("catalog.combo_create", actor=self.request.user, entity="ProductCombo", entity_id=c.pk, after=ser.data)

    def perform_update(self, ser):
        before = ComboSerializer(ser.instance).data
        c = ser.save()
        bump("catalog")
        audit.log("catalog.combo_update", actor=self.request.user, entity="ProductCombo", entity_id=c.pk, before=before,
                  after=ser.data)

    def perform_destroy(self, c):
        from sales.models import InvoiceLine
        before = ComboSerializer(c).data
        if InvoiceLine.objects.filter(combo=c).exists():
            c.is_active = False
            c.save(update_fields=["is_active"])
            audit.log("catalog.combo_switch_off", actor=self.request.user, entity="ProductCombo", entity_id=c.pk, before=before)
        else:
            c.delete()
            audit.log("catalog.combo_delete", actor=self.request.user, entity="ProductCombo", entity_id=before["id"], before=before)
        bump("catalog")


# ---------------------------------------------------------------- set promos (several products, one price)
class ProductSetItemSerializer(serializers.Serializer):
    product = serializers.IntegerField()
    qty = serializers.IntegerField(min_value=1, max_value=99, default=1)


class ProductSetSerializer(serializers.ModelSerializer):
    items = ProductSetItemSerializer(many=True, write_only=True)
    products = serializers.SerializerMethodField()
    worth = serializers.SerializerMethodField()
    live = serializers.SerializerMethodField()
    used = serializers.SerializerMethodField()

    class Meta:
        from catalog.models import ProductSet
        model = ProductSet
        fields = ["id", "name", "price", "is_active", "show_in_app", "starts", "ends", "outlets", "items", "products",
                  "worth", "live", "used"]

    def get_products(self, s):
        return [{"product": i.product_id, "name": i.product.name, "sku": i.product.sku, "qty": i.qty,
                 "max_price": str(i.product.normal_price or i.product.max_price), "images": _images(i.product)[:1] if self.context.get("app") else []}
                for i in s.items.all()]

    def get_worth(self, s):
        return str(s.worth)

    def get_live(self, s):
        return s.is_live()

    def get_used(self, s):
        from sales.models import InvoiceLine
        return InvoiceLine.objects.filter(product_set=s).exists() if self.context.get("manage") else None

    def validate(self, d):
        if "price" in d and d["price"] <= 0:
            raise serializers.ValidationError({"price": "The combo price must be above zero"})
        items = d.get("items")
        if items is not None:
            if len(items) < 2 and sum(i.get("qty", 1) for i in items) < 2:
                raise serializers.ValidationError({"items": "A combo needs at least two units (one product × 2 or more, or several products)"})
            ids = [i["product"] for i in items]
            if len(set(ids)) != len(ids):
                raise serializers.ValidationError({"items": "Each product once (use the quantity for more)"})
            if Product.objects.filter(pk__in=ids).count() != len(ids):
                raise serializers.ValidationError({"items": "Unknown product"})
        s, e = d.get("starts", getattr(self.instance, "starts", None)), d.get("ends", getattr(self.instance, "ends", None))
        if s and e and e < s:
            raise serializers.ValidationError({"ends": "Ends before it starts"})
        return d

    def _save_items(self, st, items):
        from catalog.models import ProductSetItem
        if items is None:
            return
        st.items.all().delete()
        for i in items:
            ProductSetItem.objects.create(set=st, product_id=i["product"], qty=i.get("qty", 1))

    def create(self, d):
        items, outlets = d.pop("items", None), d.pop("outlets", [])
        st = super().create(d)
        st.outlets.set(outlets)
        self._save_items(st, items)
        return st

    def update(self, st, d):
        items = d.pop("items", None)
        st = super().update(st, d)
        self._save_items(st, items)
        return st


class ProductSetViewSet(viewsets.ModelViewSet):
    """Set promos: staff read the live ones (?live=1&outlet=); HQ / catalogue managers set them up. Audited."""
    serializer_class = ProductSetSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasCap.of("invoices.create", "sales.pos", "catalog.manage")()]
        return [HasCap.of("catalog.manage")()]

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "manage": self.request.user.has_cap("catalog.manage")}

    def get_queryset(self):
        from catalog.models import ProductSet
        qs = ProductSet.objects.prefetch_related("items__product", "outlets")
        p = self.request.query_params
        if p.get("q"):
            from django.db.models import Q
            qs = qs.filter(Q(name__icontains=p["q"]) | Q(items__product__name__icontains=p["q"]) |
                           Q(items__product__sku__icontains=p["q"])).distinct()
        if p.get("live"):
            out = int(p["outlet"]) if p.get("outlet") else None
            return [s for s in qs if s.is_live(out)]
        return qs

    def perform_create(self, ser):
        s = ser.save()
        bump("catalog")
        audit.log("catalog.set_create", actor=self.request.user, entity="ProductSet", entity_id=s.pk, after=ser.data)

    def perform_update(self, ser):
        before = ProductSetSerializer(ser.instance).data
        s = ser.save()
        bump("catalog")
        audit.log("catalog.set_update", actor=self.request.user, entity="ProductSet", entity_id=s.pk, before=before,
                  after=ProductSetSerializer(s).data)

    def perform_destroy(self, s):
        from sales.models import InvoiceLine
        before = ProductSetSerializer(s).data
        if InvoiceLine.objects.filter(product_set=s).exists():
            s.is_active = False
            s.save(update_fields=["is_active"])
            audit.log("catalog.set_switch_off", actor=self.request.user, entity="ProductSet", entity_id=s.pk, before=before)
        else:
            s.delete()
            audit.log("catalog.set_delete", actor=self.request.user, entity="ProductSet", entity_id=before["id"], before=before)
        bump("catalog")


@api_view(["GET"])
@permission_classes([AllowAny])
def app_sets(request):
    """Set promos shown in the client app at ?outlet=."""
    from catalog.models import ProductSet
    if not (request.user.is_authenticated and request.user.is_internal) and not conf.get("APP_PRODUCT_PRICES"):
        return Response([])                      # set offers are prices: hidden while the app shows no prices
    out = int(request.query_params["outlet"]) if request.query_params.get("outlet") else None
    qs = ProductSet.objects.filter(show_in_app=True).prefetch_related("items__product__images", "outlets")
    rows = [s for s in qs if s.is_live(out)]
    return Response(ProductSetSerializer(rows, many=True, context={"app": True}).data)


# ---------------------------------------------------------------- discount vouchers (birthday RM 80, treatment up to RM 200…)
class DiscountVoucherSerializer(serializers.ModelSerializer):
    live = serializers.SerializerMethodField()
    scope_label = serializers.CharField(source="get_scope_display", read_only=True)

    class Meta:
        from catalog.models import DiscountVoucher
        model = DiscountVoucher
        fields = ["id", "name", "amount", "up_to", "scope", "scope_label", "is_active", "starts", "ends", "live"]

    def get_live(self, v):
        return v.is_live()

    def validate(self, d):
        if "amount" in d and d["amount"] <= 0:
            raise serializers.ValidationError({"amount": "Enter the amount off"})
        s, e = d.get("starts", getattr(self.instance, "starts", None)), d.get("ends", getattr(self.instance, "ends", None))
        if s and e and e < s:
            raise serializers.ValidationError({"ends": "Ends before it starts"})
        return d


class DiscountVoucherViewSet(viewsets.ModelViewSet):
    """Vouchers staff apply on invoice items. Staff read the live ones (?live=1); HQ / promotion managers set them up."""
    serializer_class = DiscountVoucherSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [HasCap.of("invoices.create", "sales.pos", "catalog.manage", "promo.manage")()]
        return [HasCap.of("catalog.manage", "promo.manage")()]

    def get_queryset(self):
        from catalog.models import DiscountVoucher
        qs = DiscountVoucher.objects.all()
        if self.request.query_params.get("live"):
            return [v for v in qs if v.is_live()]
        return qs

    def perform_create(self, ser):
        v = ser.save()
        audit.log("catalog.voucher_create", actor=self.request.user, entity="DiscountVoucher", entity_id=v.pk, after=ser.data)

    def perform_update(self, ser):
        before = DiscountVoucherSerializer(ser.instance).data
        v = ser.save()
        audit.log("catalog.voucher_update", actor=self.request.user, entity="DiscountVoucher", entity_id=v.pk, before=before,
                  after=DiscountVoucherSerializer(v).data)

    def perform_destroy(self, v):
        from sales.models import InvoiceLine
        before = DiscountVoucherSerializer(v).data
        if InvoiceLine.objects.filter(voucher=v).exists():
            v.is_active = False
            v.save(update_fields=["is_active"])
            audit.log("catalog.voucher_switch_off", actor=self.request.user, entity="DiscountVoucher", entity_id=v.pk, before=before)
        else:
            v.delete()
            audit.log("catalog.voucher_delete", actor=self.request.user, entity="DiscountVoucher", entity_id=before["id"], before=before)
