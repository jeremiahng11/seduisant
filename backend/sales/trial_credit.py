"""First trial → package: what she paid for her first trial can be taken off a package (or a course of sessions) she
signs afterwards, once, within TRIAL_CREDIT_DAYS of paying for the trial."""
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal

from django.utils import timezone

from core import conf, currency
from core.errors import BusinessError


def _days():
    try:
        return int(conf.get("TRIAL_CREDIT_DAYS") or 0)
    except (TypeError, ValueError):
        return 30


def _candidates(client_id):
    from sales.models import Invoice, InvoiceLine
    qs = (InvoiceLine.objects.filter(invoice__client_id=client_id, invoice__status=Invoice.Status.PAID,
                                     item_type=InvoiceLine.ItemType.SERVICE, service__one_per_client=True)
          .select_related("invoice", "service"))
    d = _days()
    if d:
        qs = qs.filter(invoice__paid_at__gte=timezone.now() - timedelta(days=d))
    return qs


def _used(line):
    from sales.models import Invoice
    return line.trial_credit_uses.exclude(invoice__status=Invoice.Status.VOID).exists()


def worth(line):
    return max(line.amount - line.refunded, Decimal("0"))


def available(client_id):
    """Paid first trials not yet taken off a package: [{line_id, invoice, service, amount, paid_at, use_by}]."""
    d = _days()
    out = []
    for l in _candidates(client_id).order_by("-invoice__paid_at"):
        if worth(l) > 0 and not _used(l):
            out.append({"line_id": l.pk, "invoice": l.invoice.code, "service": l.service.name, "amount": str(worth(l)),
                        "paid_at": l.invoice.paid_at,
                        "use_by": (l.invoice.paid_at + timedelta(days=d)).date() if d else None})
    return out


def apply(spec, client, item_type, unit_price, qty):
    """-> (new unit price, credit actually given, trial line). The credit is spread over the units, rounded down to
    the sen so it never comes to more than she paid for the trial."""
    from sales.models import InvoiceLine
    if item_type not in ("PACKAGE", "SERVICE"):
        raise BusinessError("trial_credit_item", "The first trial can only be taken off a package or treatment sessions")
    if client is None:
        raise BusinessError("trial_credit_client", "Choose the client first")
    trial = InvoiceLine.objects.select_for_update().filter(pk=spec.get("trial_credit_line_id")).first()
    if trial is None or trial.pk not in {l.pk for l in _candidates(client.pk)}:
        d = _days()
        raise BusinessError("trial_credit_unavailable", "That first trial can't be used here"
                            + (f" (it must be paid within the last {d} days)" if d else ""))
    if _used(trial):
        raise BusinessError("trial_credit_used", "This first trial was already taken off another package")
    amount = worth(trial)
    each = (amount / qty).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if each >= unit_price:
        raise BusinessError("trial_credit_too_big", f"The trial ({currency.fmt(amount)}) is more than this item's price")
    return unit_price - each, each * qty, trial


def _settings_view():
    from rest_framework.decorators import api_view, permission_classes
    from rest_framework.response import Response

    from core import audit
    from core.permissions import HasCap

    @api_view(["GET", "PUT"])
    @permission_classes([HasCap.of("settings.manage")])
    def view(request):
        """GET/PUT {days}: how long after paying for a first trial it can still be taken off a package (0 = any time)."""
        from core.models import SystemSetting
        from django.core.cache import cache
        days = _days()
        if request.method == "PUT":
            try:
                nd = int(request.data.get("days"))
            except (TypeError, ValueError):
                raise BusinessError("bad_days", "Days must be a whole number")
            if not 0 <= nd <= 365:
                raise BusinessError("bad_days", "Days must be from 0 (any time) to 365")
            SystemSetting.objects.update_or_create(key="TRIAL_CREDIT_DAYS", defaults={"value": nd})
            cache.delete("setting:TRIAL_CREDIT_DAYS")
            audit.log("settings.trial_credit", actor=request.user, entity="Setting", entity_id="trial_credit",
                      before={"days": days}, after={"days": nd})
            days = nd
        return Response({"days": days})
    return view


trial_credit_settings = _settings_view()
