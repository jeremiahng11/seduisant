from decimal import Decimal as D

import pytest

pytestmark = pytest.mark.django_db


def test_adjust_balances_history_and_access(api, hq, manager, frontdesk, tess, svc):
    from core.models import AuditLog
    from people.models import PackageBalance
    from sales.models import Invoice, Payment
    c = tess.client
    url = f"/api/clients/{c.pk}/adjustments"
    inv_before, pay_before = Invoice.objects.count(), Payment.objects.count()
    # outlet manager / front desk can't by default
    assert api(manager).get(url).status_code == 403
    assert api(frontdesk).post(url, {"kind": "WALLET", "value": "100", "reason": "x"}, format="json").status_code == 403
    # reason is required
    assert api(hq).post(url, {"kind": "WALLET", "value": "100"}, format="json").status_code == 400
    # add a missing treatment
    r = api(hq).post(url, {"kind": "NEW", "service": svc["BC-003"].pk, "sessions": 5, "value": "750",
                           "reason": "Missing from migration"}, format="json")
    assert r.status_code == 200, r.data
    bal = PackageBalance.objects.get(client=c, source="adjustment")
    assert (bal.sessions_left, bal.sessions_total, bal.value) == (5, 5, D("750.00"))
    # sessions down, then value
    r = api(hq).post(url, {"kind": "SESSIONS", "balance": bal.pk, "value": 3, "reason": "Used 2 in old system"}, format="json")
    assert r.status_code == 200 and PackageBalance.objects.get(pk=bal.pk).sessions_left == 3
    assert api(hq).post(url, {"kind": "SESSIONS", "balance": bal.pk, "value": -1, "reason": "x x"}, format="json").status_code == 400
    api(hq).post(url, {"kind": "VALUE", "balance": bal.pk, "value": "450", "reason": "Value per old record"}, format="json")
    # voucher moves the wallet with it; wallet set directly
    c.wallet_balance = D("50"); c.save()
    api(hq).post(url, {"kind": "VOUCHER", "value": "200", "reason": "Voucher not migrated"}, format="json")
    c.refresh_from_db()
    assert c.legacy_voucher_balance == D("200.00") and c.wallet_balance == D("250.00")
    r = api(hq).post(url, {"kind": "WALLET", "value": "300", "reason": "Cash wallet correction"}, format="json")
    c.refresh_from_db()
    assert c.wallet_balance == D("300.00")
    h = r.data["history"]
    assert [x["kind"] for x in h] == ["WALLET", "VOUCHER", "VALUE", "SESSIONS", "NEW"]
    assert h[0]["before"] == "250.00" and h[0]["after"] == "300.00" and h[0]["reason"] == "Cash wallet correction"
    assert h[0]["by_name"] == hq.name and h[3]["before"] == "5.00" and h[3]["after"] == "3.00"
    # no invoice or payment made; logged
    assert Invoice.objects.count() == inv_before and Payment.objects.count() == pay_before
    assert AuditLog.objects.filter(action="client.balance_adjust").count() == 5
    # an admin can give the feature to chosen staff
    manager.extra_caps = ["clients.adjust_balance"]
    manager.save()
    from core.models import User
    m = User.objects.get(pk=manager.pk)
    assert api(m).get(url).status_code == 200
