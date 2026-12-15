"""Daily outlet PIN. HQ holds the PIN; outlets request it; every use is audited."""
import secrets

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.utils import timezone

from core import audit, conf
from core.crypto import decrypt, encrypt
from core.errors import BusinessError
from core.models import DailyPin, Outlet, PinRequest, Role
from core.notify import notify


def today():
    return timezone.localdate()


def ensure_pin(outlet, date=None):
    date = date or today()
    pin = DailyPin.objects.filter(outlet=outlet, date=date).first()
    if pin:
        return pin
    code = f"{secrets.randbelow(10000):04d}"
    pin, _ = DailyPin.objects.get_or_create(
        outlet=outlet, date=date, defaults={"pin_hash": make_password(code), "pin_encrypted": encrypt(code)}
    )
    return pin


def rotate_all(date=None):
    n = 0
    for o in Outlet.objects.filter(is_active=True):
        ensure_pin(o, date)
        n += 1
    return n


def regenerate(outlet, by):
    by.require("pins.hold")
    DailyPin.objects.filter(outlet=outlet, date=today()).delete()
    pin = ensure_pin(outlet)
    audit.log("pin.regenerate", actor=by, outlet=outlet, entity="DailyPin", entity_id=pin.pk)
    return pin


def reveal(outlet, by):
    by.require("pins.hold")
    pin = ensure_pin(outlet)
    audit.log("pin.reveal", actor=by, outlet=outlet, entity="DailyPin", entity_id=pin.pk)
    return decrypt(pin.pin_encrypted)


def request_pin(user, reason):
    user.require("pins.request")
    if not user.outlet_id:
        raise BusinessError("no_outlet", "You are not assigned to an outlet")
    req = PinRequest.objects.create(outlet_id=user.outlet_id, requested_by=user, reason=reason[:200])
    from core.models import User
    for admin in User.objects.filter(role__in=[Role.OWNER, Role.HQ_ADMIN], is_active=True):
        notify(admin, "pin_request", f"PIN request · {req.outlet.name}", f"{user.name}: {reason}", request_id=req.id)
    audit.log("pin.request", actor=user, outlet=req.outlet_id, entity="PinRequest", entity_id=req.pk, after={"reason": reason})
    return req


def decide_request(req, by, approve):
    by.require("pins.hold")
    if req.status != PinRequest.Status.PENDING:
        raise BusinessError("already_decided", "This request was already handled")
    req.status = PinRequest.Status.APPROVED if approve else PinRequest.Status.DECLINED
    req.decided_by, req.decided_at = by, timezone.now()
    req.save(update_fields=["status", "decided_by", "decided_at"])
    if approve:
        code = decrypt(ensure_pin(req.outlet).pin_encrypted)
        notify(req.requested_by, "pin_sent", "Today's outlet PIN", f"PIN for {req.outlet.name} today: {code}",
               request_id=req.id)
    audit.log("pin.request." + ("approve" if approve else "decline"), actor=by, outlet=req.outlet_id,
              entity="PinRequest", entity_id=req.pk)
    return req


def verify(outlet_id, code, user, action, entity="", entity_id=""):
    """Raise unless `code` is today's PIN for the outlet. Locks the user out after repeated failures."""
    lock_key = f"pinlock:{user.pk}:{outlet_id}"
    attempts = cache.get(lock_key, 0)
    if attempts >= int(conf.get("PIN_MAX_ATTEMPTS")):
        raise BusinessError("pin_locked", "Too many wrong PINs. Try again later or ask HQ.", 423)
    pin = DailyPin.objects.filter(outlet_id=outlet_id, date=today()).first()
    if not pin or not code or not check_password(str(code), pin.pin_hash):
        cache.set(lock_key, attempts + 1, int(conf.get("PIN_LOCK_MINUTES")) * 60)
        audit.log("pin.failed", actor=user, outlet=outlet_id, entity=entity, entity_id=entity_id,
                  after={"action": action, "attempt": attempts + 1})
        raise BusinessError("pin_invalid", "Wrong or missing PIN", 403)
    cache.delete(lock_key)
    DailyPin.objects.filter(pk=pin.pk).update(uses=pin.uses + 1)
    audit.log("pin.used", actor=user, outlet=outlet_id, entity=entity, entity_id=entity_id,
              after={"action": action}, pin_used=True)
    return True


def authorise(user, outlet_id, pin, direct_cap, action, entity="", entity_id=""):
    """Protected action gate: users with `direct_cap` (HQ) pass; everyone else needs today's PIN."""
    if user.has_cap(direct_cap):
        return "direct"
    verify(outlet_id, pin, user, action, entity, entity_id)
    return "pin"
