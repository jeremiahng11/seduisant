"""IC / NRIC / passport numbers of clients: stored encrypted, shown as the last 4 characters, revealed only on request
(and every reveal is logged)."""
import hashlib
import hmac
import re

from django.conf import settings

from core.errors import BusinessError

MYKAD = re.compile(r"^\d{12}$")


def normalise(raw):
    """'900101-01-1234' / '900101011234' -> '900101-01-1234'; a passport is kept as typed (upper case, no spaces)."""
    s = re.sub(r"[\s-]", "", str(raw or "")).upper()
    if not s:
        return ""
    if not re.fullmatch(r"[A-Z0-9]{5,20}", s):
        raise BusinessError("bad_ic", "Enter the IC as 12 digits (e.g. 900101-01-1234) or a passport number")
    if s.isdigit() and not MYKAD.match(s):
        raise BusinessError("bad_ic", "A MyKad number has 12 digits, e.g. 900101-01-1234")
    return f"{s[:6]}-{s[6:8]}-{s[8:]}" if MYKAD.match(s) else s


def fingerprint(ic):
    return hmac.new(settings.SECRET_KEY.encode(), re.sub(r"[\s-]", "", ic).upper().encode(), hashlib.sha256).hexdigest()


def set_ic(client, raw):
    """Set or clear a client's IC. Returns the clash (another client with the same IC) or None."""
    from core import crypto
    from people.models import Client
    ic = normalise(raw)
    if not ic:
        client.ic_number_enc, client.ic_last4, client.ic_hash = "", "", ""
        return None
    fp = fingerprint(ic)
    clash = Client.objects.filter(ic_hash=fp).exclude(pk=client.pk).select_related("user").first()
    client.ic_number_enc, client.ic_last4, client.ic_hash = crypto.encrypt(ic), ic.replace("-", "")[-4:], fp
    return clash


def masked(client):
    return f"•••• {client.ic_last4}" if client.ic_last4 else ""


def reveal(client):
    from core import crypto
    return crypto.decrypt(client.ic_number_enc) if client.ic_number_enc else ""
