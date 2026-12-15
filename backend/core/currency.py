"""Platform currency. MYR by default; HQ can switch to SGD in Settings.

Every invoice stores the currency it was issued in, so a later switch never relabels old sales.
"""
from decimal import Decimal

from core import conf

CURRENCIES = {
    "MYR": {"code": "MYR", "symbol": "RM", "name": "Malaysian Ringgit", "locale": "en-MY"},
    "SGD": {"code": "SGD", "symbol": "S$", "name": "Singapore Dollar", "locale": "en-SG"},
}
CHOICES = [(k, v["name"]) for k, v in CURRENCIES.items()]


def code():
    c = str(conf.get("CURRENCY") or "MYR").upper()
    return c if c in CURRENCIES else "MYR"


def info(c=None):
    return CURRENCIES[c or code()]


def fmt(amount, c=None):
    return f"{info(c)['symbol']} {Decimal(str(amount or 0)):,.2f}"
