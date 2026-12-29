"""Discount pricing: staff see the maximum price and may give up to a capped % off it on an invoice."""
from decimal import ROUND_HALF_UP, Decimal

from core import conf

KINDS = ["SERVICE", "PACKAGE", "PRODUCT"]
CENT = Decimal("0.01")


def rule():
    v = str(conf.get("PRICING_RULE") or "DISCOUNT").upper()
    return v if v in ("DISCOUNT", "RANGE") else "DISCOUNT"


def company_cap(kind):
    try:
        v = Decimal(str(conf.get(f"MAX_DISCOUNT_{kind}")))
    except Exception:
        v = Decimal("45")
    return min(max(v, Decimal("0")), Decimal("100"))


def cap_for(kind, item):
    v = getattr(item, "max_discount", None)
    return Decimal(v) if v is not None else company_cap(kind)


def sees_full_prices(user):
    """Minimum and normal prices are for management; everyone else sees the maximum price only."""
    return bool(user and getattr(user, "is_authenticated", False) and
                (user.has_cap("catalog.manage") or user.has_cap("pricing.approve")))


def can_exceed_cap(user):
    return bool(user and user.has_cap("pricing.approve"))


def price_after(list_price, pct):
    return (Decimal(list_price) * (Decimal("100") - Decimal(pct)) / Decimal("100")).quantize(CENT, ROUND_HALF_UP)


def pct_off(list_price, price):
    list_price = Decimal(list_price)
    if list_price <= 0:
        return Decimal("0")
    return ((list_price - Decimal(price)) * Decimal("100") / list_price).quantize(CENT, ROUND_HALF_UP)


def fmt(v):
    """45.00 → "45", 12.50 → "12.5"."""
    return f"{Decimal(v).normalize():f}"
