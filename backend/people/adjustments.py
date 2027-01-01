"""Manual balance adjustments on a client's profile (HQ / admin, or staff given 'clients.adjust_balance').

GET  /api/clients/{id}/adjustments   current balances + history
POST /api/clients/{id}/adjustments   {kind, reason, ...}
  SESSIONS  {balance, value}      set the sessions left on a treatment / package balance
  VALUE     {balance, value}      set the RM value still owed to her on that balance
  NEW       {service, package?, sessions, value?, expires?}   add a treatment / package missing from migration
  VOUCHER   {value}               set her credit voucher balance (part of the wallet: the wallet moves with it)
  WALLET    {value}               set her wallet balance (total credit she can spend)
No invoice is made, so sales, collections and staff commission are unaffected. Every change is logged.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from rest_framework import serializers

from core import audit
from core.errors import BusinessError
from people.models import BalanceAdjustment, Client, PackageBalance, SessionLedger

K = BalanceAdjustment.Kind


class AdjustmentSerializer(serializers.ModelSerializer):
    by_name = serializers.CharField(source="by.name", read_only=True, default="")
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = BalanceAdjustment
        fields = ["id", "at", "kind", "kind_label", "item", "before", "after", "reason", "by_name", "balance"]


def _num(v, what, whole=False):
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, AttributeError):
        raise BusinessError("bad_value", f"Enter {what}")
    if d < 0:
        raise BusinessError("bad_value", f"{what[0].upper() + what[1:]} can't be negative")
    if whole and d != d.to_integral_value():
        raise BusinessError("bad_value", f"{what[0].upper() + what[1:]} must be a whole number")
    return d if not whole else int(d)


def _label(bal):
    return (bal.package.name if bal.package_id else bal.service.name)[:160]


def summary(client):
    from people.api import PackageBalanceSerializer
    bals = client.packages.select_related("service__category", "package").order_by("-created_at")
    return {"wallet": str(client.wallet_balance), "voucher": str(client.legacy_voucher_balance),
            "balances": PackageBalanceSerializer(bals, many=True).data,
            "history": AdjustmentSerializer(client.adjustments.select_related("by")[:300], many=True).data}


@transaction.atomic
def adjust(client_id, data, by):
    kind = (data.get("kind") or "").upper()
    reason = (data.get("reason") or "").strip()
    if kind not in K.values:
        raise BusinessError("bad_kind", "Choose what to adjust")
    if len(reason) < 3:
        raise BusinessError("reason_required", "Enter the reason for the adjustment")
    c = Client.objects.select_for_update().get(pk=client_id)
    bal, item = None, ""
    if kind in (K.SESSIONS, K.VALUE):
        try:
            bal = PackageBalance.objects.select_for_update(of=("self",)).select_related("service", "package").get(
                pk=data.get("balance"), client=c)
        except (PackageBalance.DoesNotExist, ValueError, TypeError):
            raise BusinessError("not_found", "Choose one of her treatments / packages")
        item = _label(bal)
        if kind == K.SESSIONS:
            new = _num(data.get("value"), "the sessions left", whole=True)
            before = bal.sessions_left
            if new == before:
                raise BusinessError("no_change", "That's already the number of sessions left")
            delta = new - before
            bal.sessions_left = new
            bal.sessions_total = max(bal.sessions_total + max(delta, 0), new + bal.sessions_locked)
            bal.save(update_fields=["sessions_left", "sessions_total"])
            SessionLedger.objects.create(balance=bal, delta=delta, kind=SessionLedger.Kind.ADJUST, by=by)
        else:
            new = _num(data.get("value"), "the balance value").quantize(Decimal("0.01"))
            before = bal.value
            bal.value = new
            bal.save(update_fields=["value"])
    elif kind == K.NEW:
        from catalog.models import Package, Service
        pkg = None
        if data.get("package"):
            pkg = Package.objects.select_related("service").filter(pk=data["package"]).first()
            if pkg is None:
                raise BusinessError("bad_package", "Choose the package")
        try:
            svc = pkg.service if pkg and not data.get("service") else Service.objects.get(pk=data.get("service"))
        except (Service.DoesNotExist, ValueError, TypeError):
            raise BusinessError("bad_service", "Choose the treatment")
        n = _num(data.get("sessions"), "the number of sessions", whole=True)
        if n < 1:
            raise BusinessError("bad_value", "Enter at least 1 session")
        exp = None
        if data.get("expires"):
            try:
                exp = date.fromisoformat(data["expires"])
            except ValueError:
                raise BusinessError("bad_date", "Expiry must be a date")
        val = _num(data.get("value") or 0, "the balance value").quantize(Decimal("0.01"))
        bal = PackageBalance.objects.create(client=c, service=svc, package=pkg, sessions_total=n, sessions_left=n,
                                            expires=exp, value=val, source="adjustment", note=reason[:120])
        SessionLedger.objects.create(balance=bal, delta=n, kind=SessionLedger.Kind.ADJUST, by=by)
        item, before, new = _label(bal), 0, n
    else:
        new = _num(data.get("value"), "the new balance").quantize(Decimal("0.01"))
        if kind == K.VOUCHER:
            before = c.legacy_voucher_balance
            c.wallet_balance += new - before        # vouchers are part of the wallet
            if c.wallet_balance < 0:
                raise BusinessError("bad_value", "Her wallet would go below zero")
            c.legacy_voucher_balance = new
            c.save(update_fields=["wallet_balance", "legacy_voucher_balance"])
            item = "Credit voucher"
        else:
            before = c.wallet_balance
            c.wallet_balance = new
            c.save(update_fields=["wallet_balance"])
            item = "Wallet"
        if new == before:
            raise BusinessError("no_change", "That's already her balance")
    a = BalanceAdjustment.objects.create(client=c, kind=kind, balance=bal, item=item, before=before, after=new,
                                         reason=reason[:300], by=by)
    audit.log("client.balance_adjust", actor=by, entity="Client", entity_id=c.pk,
              before={"kind": kind, "item": item, "value": str(before)},
              after={"kind": kind, "item": item, "value": str(new), "reason": reason[:300], "client": c.code,
                     "balance": bal.pk if bal else None, "wallet": str(c.wallet_balance)})
    return a
