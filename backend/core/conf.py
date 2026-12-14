from decimal import Decimal

from django.conf import settings
from django.core.cache import cache


def get(key):
    """Business setting: SystemSetting row overrides settings.SEDUISANT default. Cached for 60 s."""
    ck = f"setting:{key}"
    val = cache.get(ck)
    if val is None:
        from core.models import SystemSetting
        row = SystemSetting.objects.filter(key=key).values_list("value", flat=True).first()
        val = row if row is not None else settings.SEDUISANT[key]
        cache.set(ck, val, 60)
    return val


def get_decimal(key):
    return Decimal(str(get(key)))
