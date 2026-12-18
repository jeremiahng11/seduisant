from django.db import transaction

from core.middleware import client_ip, current_request
from core.models import AuditLog


def _jsonable(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    return str(v)


def log(action, *, actor=None, outlet=None, entity="", entity_id="", before=None, after=None, pin_used=False):
    req = current_request()
    if actor is None and req is not None and getattr(req, "user", None) is not None and req.user.is_authenticated:
        actor = req.user
    with transaction.atomic():
        last = AuditLog.objects.select_for_update().order_by("-id").values_list("hash", flat=True).first()
        entry = AuditLog(
            actor=actor if actor and actor.pk else None,
            actor_role=getattr(actor, "role", "") or "",
            outlet_id=getattr(outlet, "pk", outlet) if outlet is not None else getattr(actor, "outlet_id", None),
            action=action, entity=entity, entity_id=str(entity_id or "")[:40],
            before=_jsonable(before), after=_jsonable(after),
            ip=client_ip(req), device=(req.META.get("HTTP_X_DEVICE_ID", "")[:120] if req else ""),
            pin_used=pin_used, prev_hash=last or "",
        )
        entry.hash = entry.compute_hash()
        entry.save()
    return entry


def verify_chain(limit=None):
    """Return (ok, first_bad_id). Recomputes every hash in order."""
    prev = ""
    qs = AuditLog.objects.order_by("id")
    if limit:
        qs = qs[:limit]
    for e in qs.iterator():
        if e.prev_hash != prev or e.compute_hash() != e.hash:
            return False, e.id
        prev = e.hash
    return True, None
