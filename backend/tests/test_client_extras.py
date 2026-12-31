"""Client IC number, referral gift, confirming a treatment at the counter (first trials), paying from the wallet."""
from datetime import datetime, time, timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from bookings.models import Appointment
from core.models import AuditLog
from people.models import Client, PackageBalance

pytestmark = pytest.mark.django_db


def _at(days, h, m):
    return timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=days), time(h, m))).isoformat()


# ---------------------------------------------------------------- IC / NRIC
def test_ic_is_stored_encrypted_and_shown_masked(api, frontdesk, cindy, tess):
    c = tess.client
    r = api(frontdesk).patch(f"/api/clients/{c.pk}", {"ic_number": "900101011234"}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["ic_masked"] == "•••• 1234" and "ic_number" not in r.data
    c.refresh_from_db()
    assert c.ic_last4 == "1234" and "900101" not in c.ic_number_enc
    full = api(frontdesk).get(f"/api/clients/{c.pk}/ic")
    assert full.status_code == 200 and full.data["ic_number"] == "900101-01-1234"
    assert AuditLog.objects.filter(action="client.ic_view", entity_id=str(c.pk)).exists()
    assert AuditLog.objects.filter(action="client.ic_set", entity_id=str(c.pk)).exists()
    assert api(cindy).get(f"/api/clients/{c.pk}/ic").status_code in (403, 404)
    # wrong formats and the same IC on a second client are refused
    assert api(frontdesk).patch(f"/api/clients/{c.pk}", {"ic_number": "9001011234"}, format="json").status_code == 400
    r = api(frontdesk).post("/api/clients", {"name": "Twin Sister", "phone": "0127776666", "ic_number": "900101-01-1234"},
                            format="json")
    assert r.status_code == 409 and r.data["code"] == "ic_exists"
    r = api(frontdesk).post("/api/clients", {"name": "Passport Lady", "phone": "0127776667", "ic_number": "a1234567"},
                            format="json")
    assert r.status_code == 201 and r.data["ic_masked"] == "•••• 4567"


# ---------------------------------------------------------------- referral
def test_referred_client_gets_her_own_free_treatment(api, owner, frontdesk, tess, svc):
    gift = svc["FC-024"]
    r = api(owner).put("/api/settings/referral", {"service": gift.pk, "days": 60}, format="json")
    assert r.status_code == 200 and r.data["service_name"] == gift.name
    r = api(frontdesk).post("/api/clients", {"name": "Customer B", "phone": "0128889999", "referred_by": tess.client.pk},
                            format="json")
    assert r.status_code == 201, r.data
    b = Client.objects.get(pk=r.data["id"])
    assert r.data["referred_by_name"].startswith(tess.name)
    bal = PackageBalance.objects.get(client=b, source="referral")
    assert (bal.service_id, bal.sessions_left, bal.value) == (gift.pk, 1, D("0"))
    assert bal.expires == timezone.localdate() + timedelta(days=60)
    assert r.data["referral_gift"]["service"] == gift.name
    # only once: changing who referred her doesn't give a second one
    other = Client.objects.exclude(pk__in=[b.pk, tess.client.pk]).first()
    if other:
        api(frontdesk).patch(f"/api/clients/{b.pk}", {"referred_by": other.pk}, format="json")
    assert PackageBalance.objects.filter(client=b, source="referral").count() == 1
    # set later on an existing client: she gets it then
    c = Client.objects.create(user=type(tess).objects.create_user("+60127770000", name="Customer C", role="CLIENT"), code="CC1",
                              home_outlet=frontdesk.outlet)
    r = api(frontdesk).patch(f"/api/clients/{c.pk}", {"referred_by": tess.client.pk}, format="json")
    assert r.status_code == 200 and PackageBalance.objects.filter(client=c, source="referral").exists()
    assert AuditLog.objects.filter(action="referral.gift", entity_id=str(c.pk)).exists()
    # no treatment chosen -> nothing given
    api(owner).put("/api/settings/referral", {"service": None}, format="json")
    r = api(frontdesk).post("/api/clients", {"name": "Customer D", "phone": "0128889998", "referred_by": tess.client.pk},
                            format="json")
    assert not PackageBalance.objects.filter(client_id=r.data["id"]).exists()


# ---------------------------------------------------------------- first trial: confirm at the counter
def test_trial_client_confirms_at_the_counter_so_points_count(outlet_pay, api, frontdesk, manager, cindy, tess, jb, svc):
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(3, 10, 0), "items": [{"service_id": s.pk}]}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    Appointment.objects.filter(pk=a.pk).update(start=timezone.now() - timedelta(hours=2), end=timezone.now() - timedelta(hours=1))
    assert api(cindy).post(f"/api/appointments/{a.pk}/beautician-confirm", {}, format="json").status_code == 200
    last4 = tess.phone[-4:]
    # the beautician can't confirm for the client
    r = api(cindy).post(f"/api/appointments/{a.pk}/client-confirm-desk", {"phone_last4": last4}, format="json")
    assert r.status_code in (403, 404)
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/client-confirm-desk", {"phone_last4": "0000"}, format="json")
    assert r.status_code == 400 and r.data["code"] == "wrong_digits"
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/client-confirm-desk", {"phone_last4": last4}, format="json")
    assert r.status_code == 200, r.data
    a.refresh_from_db()
    assert a.status == "COMPLETED" and all(i.sp_status == "ELIGIBLE" for i in a.items.all())
    assert AuditLog.objects.filter(action="treatment.client_confirm_desk", entity_id=str(a.pk)).exists()


# ---------------------------------------------------------------- wallet
def test_pay_with_wallet_balance(api, frontdesk, tess, jb, svc):
    c = tess.client
    Client.objects.filter(pk=c.pk).update(wallet_balance=D("100"))
    s = svc["FC-024"]
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": c.pk,
                                                "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]}, format="json").data
    total = D(inv["total"])
    assert D(inv["client_wallet"]) == D("100")
    # more than she has: refused, nothing taken
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [{"method": "WALLET", "amount": "150"}]}, format="json")
    assert r.status_code == 400 and r.data["code"] in ("wallet_short", "amount_mismatch")
    c.refresh_from_db()
    assert c.wallet_balance == D("100")
    # RM 100 from the wallet + the rest in cash
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [
        {"method": "WALLET", "amount": "100"}, {"method": "CASH", "amount": str(total - 100)}]}, format="json")
    assert r.status_code == 200 and r.data["status"] == "PAID", r.data
    c.refresh_from_db()
    assert c.wallet_balance == D("0")
    assert AuditLog.objects.filter(action="wallet.pay", entity_id=str(c.pk)).exists()


def test_walk_in_has_no_wallet(api, frontdesk, jb, svc):
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk,
                                                                            "qty": 1}]}, format="json").data
    r = api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"payments": [{"method": "WALLET", "amount": inv["total"]}]},
                            format="json")
    assert r.status_code == 400 and r.data["code"] == "wallet_no_client"


# ---------------------------------------------------------------- first trial taken off the package
def test_first_trial_price_comes_off_the_package(api, frontdesk, hq, tess, jb, svc):
    from datetime import timedelta as td
    from sales.models import Invoice
    trial, course = svc["FC-001"], svc["FC-024"]
    assert trial.one_per_client
    c = tess.client
    t = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": c.pk,
                                              "lines": [{"item_type": "SERVICE", "item_id": trial.pk, "qty": 1}]}, format="json").data
    api(frontdesk).post(f"/api/invoices/{t['id']}/pay", {"method": "CASH", "amount": t["total"]}, format="json")
    paid = D(t["total"])
    avail = api(frontdesk).get(f"/api/clients/{c.pk}/trial-credits").data
    assert len(avail) == 1 and D(avail[0]["amount"]) == paid
    tid = avail[0]["line_id"]
    # 10 sessions after the trial: the trial price comes off (spread over the sessions)
    body = {"outlet": jb.pk, "client": c.pk, "lines": [{"item_type": "SERVICE", "item_id": course.pk, "qty": 10,
                                                        "trial_credit_line_id": tid}]}
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 201, r.data
    line = r.data["lines"][0]
    each = (paid / 10).quantize(D("0.01"))
    assert D(line["trial_credit"]) == each * 10 and D(line["unit_price"]) == course.max_price - each
    assert D(r.data["total"]) == course.max_price * 10 - each * 10
    assert api(frontdesk).get(f"/api/clients/{c.pk}/trial-credits").data == []
    # only once
    r2 = api(frontdesk).post("/api/invoices", body, format="json")
    assert r2.status_code == 400 and r2.data["code"] == "trial_credit_used"
    # cancelling that invoice frees it again
    assert api(hq).post(f"/api/invoices/{r.data['id']}/void", {"reason": "Wrong package"}, format="json").status_code == 200
    assert len(api(frontdesk).get(f"/api/clients/{c.pk}/trial-credits").data) == 1
    # too long ago (more than 30 days): not offered
    Invoice.objects.filter(pk=t["id"]).update(paid_at=timezone.now() - td(days=31))
    assert api(frontdesk).get(f"/api/clients/{c.pk}/trial-credits").data == []
    assert api(frontdesk).post("/api/invoices", body, format="json").data["code"] == "trial_credit_unavailable"


# ---------------------------------------------------------------- customer code
def test_customer_code_set_suggested_unique_and_editable(api, frontdesk, tess, jb):
    for i, code in enumerate(["JBA010", "JBJ226", "JBJ227", "JBB044"]):
        u = type(tess).objects.create_user(f"+6012300{i:04d}", name=f"Old {i}", role="CLIENT")
        Client.objects.create(user=u, code=f"OLD{i}", legacy_code=code, home_outlet=jb)
    s = api(frontdesk).get("/api/clients/suggest-code", {"outlet": jb.pk, "name": "Joyce Lim"}).data["code"]
    assert s == "JBJ228"
    assert api(frontdesk).get("/api/clients/suggest-code", {"outlet": jb.pk, "name": "Kelly"}).data["code"] == "JBK001"
    r = api(frontdesk).post("/api/clients", {"name": "Joyce Lim", "phone": "0127001234", "home_outlet": jb.pk,
                                             "customer_code": "jbj228"}, format="json")
    assert r.status_code == 201 and r.data["legacy_code"] == "JBJ228"
    r = api(frontdesk).post("/api/clients", {"name": "Joyce Two", "phone": "0127001235", "customer_code": "JBJ228"}, format="json")
    assert r.status_code == 409 and r.data["code"] == "code_exists"
    # change it on the profile (audited); can't take someone else's
    c = tess.client
    assert api(frontdesk).patch(f"/api/clients/{c.pk}", {"legacy_code": "JBJ227"}, format="json").status_code == 409
    r = api(frontdesk).patch(f"/api/clients/{c.pk}", {"legacy_code": "JBT001"}, format="json")
    assert r.status_code == 200 and r.data["legacy_code"] == "JBT001"
    assert AuditLog.objects.filter(action="client.code", entity_id=str(c.pk)).exists()
    # findable by it
    assert any(x["id"] == c.pk for x in api(frontdesk).get("/api/clients", {"q": "JBT001"}).data["results"])


def test_upcoming_board_can_show_a_year_ahead(api, frontdesk, cindy, tess, jb, svc):
    far = timezone.localdate() + timedelta(days=150)
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(150, 11, 0), "items": [{"service_id": svc["FC-024"].pk}]}, format="json")
    assert r.status_code == 201, r.data
    today = timezone.localdate()
    b = api(frontdesk).get("/api/appointments/board", {"from": today.isoformat(), "to": (today + timedelta(days=365)).isoformat()})
    assert b.status_code == 200 and any(x["id"] == r.data["id"] for x in b.data["rows"]) and b.data["truncated"] is False
    assert far.isoformat() in {timezone.localtime(x["start"]).date().isoformat() if hasattr(x["start"], "tzinfo") else str(x["start"])[:10]
                               for x in b.data["rows"]}
    bad = api(frontdesk).get("/api/appointments/board", {"from": today.isoformat(), "to": (today + timedelta(days=400)).isoformat()})
    assert bad.status_code == 400


def test_previous_balance_payment_split_between_staff(api, frontdesk, tess, cindy, wendy):
    from sales.models import Invoice, LineCredit
    c = tess.client
    Client.objects.filter(pk=c.pk).update(outstanding=D("2100"))
    body = {"amount": "1000", "method": "CASH",
            "credits": [{"staff_id": cindy.staff_profile.pk, "share": 60}, {"staff_id": wendy.staff_profile.pk, "share": 40}]}
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", body, format="json")
    assert r.status_code == 201, r.data
    inv = Invoice.objects.get(pk=r.data["invoice_id"])
    got = sorted((lc.staff_id, lc.share) for lc in LineCredit.objects.filter(line__invoice=inv))
    assert got == sorted([(cindy.staff_profile.pk, D("60")), (wendy.staff_profile.pk, D("40"))])
    assert D(r.data["outstanding"]) == D("1100")
    bad = {**body, "credits": [{"staff_id": cindy.staff_profile.pk, "share": 60}, {"staff_id": wendy.staff_profile.pk, "share": 30}]}
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", bad, format="json")
    assert r.status_code == 400 and r.data["code"] == "bad_credit"
    # one person (old way) still works
    r = api(frontdesk).post(f"/api/clients/{c.pk}/balance-payment", {"amount": "100", "method": "CASH",
                                                                     "credit_staff": cindy.staff_profile.pk}, format="json")
    assert r.status_code == 201
