"""Referral gift: when Customer B is registered as referred by Customer A, B gets one free treatment in her own
account (as a 1-session package), which she books like any package. Which treatment, and for how long, is set by HQ
in Settings; with no treatment chosen, nothing is given."""
from datetime import timedelta

from django.utils import timezone

from core import audit, conf

SOURCE = "referral"


def settings_now():
    from catalog.models import Service
    sid = str(conf.get("REFERRAL_GIFT_SERVICE") or "").strip()
    svc = Service.objects.filter(pk=int(sid)).first() if sid.isdigit() else None
    return svc, int(conf.get("REFERRAL_GIFT_DAYS") or 90)


def gift_of(client):
    from people.models import PackageBalance
    return PackageBalance.objects.select_related("service").filter(client=client, source=SOURCE).first()


def maybe_give_gift(client, by):
    """Give her the referral treatment once, if one is set up and she was referred by someone."""
    from people.models import PackageBalance, SessionLedger
    from core.notify import notify
    if client.referred_by_id is None or gift_of(client) is not None:
        return None
    svc, days = settings_now()
    if svc is None:
        return None
    ref = client.referred_by
    bal = PackageBalance.objects.create(
        client=client, service=svc, sessions_total=1, sessions_left=1, source=SOURCE,
        expires=timezone.localdate() + timedelta(days=days) if days else None,
        note=f"Referral gift · referred by {ref.user.name} ({ref.code})"[:120])
    SessionLedger.objects.create(balance=bal, delta=1, kind=SessionLedger.Kind.PURCHASE, by=by)
    audit.log("referral.gift", actor=by, entity="Client", entity_id=client.pk,
              after={"referred_by": ref.code, "service": svc.sku or svc.name, "expires": bal.expires})
    notify(client.user, "referral_gift", f"A free {svc.name} is waiting for you",
           f"Thanks to {ref.user.name}'s referral. Book it from My packages"
           + (f" by {bal.expires:%d %b %Y}." if bal.expires else "."))
    return bal


def settings_api():
    from rest_framework.decorators import api_view, permission_classes
    from rest_framework.response import Response

    from core.errors import BusinessError
    from core.permissions import HasCap

    @api_view(["GET", "PUT"])
    @permission_classes([HasCap.of("settings.manage")])
    def view(request):
        """GET/PUT {service: id | null, days}: the free treatment a referred client gets."""
        from catalog.models import Service
        from core.models import SystemSetting
        from django.core.cache import cache
        svc, days = settings_now()
        if request.method == "PUT":
            sid = request.data.get("service")
            new = Service.objects.filter(pk=sid).first() if sid not in (None, "", 0, "0") else None
            if sid not in (None, "", 0, "0") and new is None:
                raise BusinessError("bad_service", "Choose a treatment from the menu")
            try:
                nd = int(request.data.get("days", days))
            except (TypeError, ValueError):
                raise BusinessError("bad_days", "Days must be a whole number")
            if not 0 <= nd <= 730:
                raise BusinessError("bad_days", "Days must be from 0 (no expiry) to 730")
            for key, val in (("REFERRAL_GIFT_SERVICE", str(new.pk) if new else ""), ("REFERRAL_GIFT_DAYS", nd)):
                SystemSetting.objects.update_or_create(key=key, defaults={"value": val})
                cache.delete(f"setting:{key}")
            audit.log("settings.referral", actor=request.user, entity="Setting", entity_id="referral",
                      before={"service": svc.pk if svc else None, "days": days},
                      after={"service": new.pk if new else None, "days": nd})
            svc, days = new, nd
        return Response({"service": svc.pk if svc else None, "service_name": svc.name if svc else None, "days": days})
    return view


referral_settings = settings_api()
