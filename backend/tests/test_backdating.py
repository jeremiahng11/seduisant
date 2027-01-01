"""Back-dated bookings, sales and payments: staff need the outlet's daily PIN; admin accounts don't."""
from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from bookings.models import Appointment
from core import pins
from sales.models import Invoice, Payment

pytestmark = pytest.mark.django_db


def _past(days, h=11):
    t = timezone.localtime() - timedelta(days=days)
    return t.replace(hour=h, minute=0, second=0, microsecond=0)


def test_backdated_booking_needs_pin_for_staff(api, frontdesk, hq, tess, cindy, jb, svc):
    start = _past(3)
    body = {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk, "start": start.isoformat(),
            "end": (start + timedelta(hours=1)).isoformat(), "items": [{"service_id": svc["FC-024"].pk}]}
    assert api(frontdesk).post("/api/appointments", body, format="json").data["code"] == "in_past"   # not asked for
    r = api(frontdesk).post("/api/appointments", {**body, "backdate": True}, format="json")
    assert r.status_code == 403 and r.data.get("pin_required")
    pin = pins.reveal(jb, hq)
    r = api(frontdesk).post("/api/appointments", {**body, "backdate": True, "pin": pin}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    assert a.status == "CONFIRMED" and a.start == start
    # an admin account needs no PIN
    r = api(hq).post("/api/appointments", {**body, "start": _past(4).isoformat(),
                                           "end": (_past(4) + timedelta(hours=1)).isoformat(), "backdate": True}, format="json")
    assert r.status_code == 201, r.data
    # clients can never book in the past
    assert api(tess).post("/api/appointments", {**body, "backdate": True}, format="json").status_code in (400, 403)


def test_backdated_sale_and_payment(api, frontdesk, hq, tess, jb, svc):
    when = _past(5)
    body = {"outlet": jb.pk, "client": tess.client.pk, "sale_date": when.isoformat(),
            "lines": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]}
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 403 and r.data.get("pin_required")
    assert not Invoice.objects.filter(client=tess.client).exists()           # nothing saved without the PIN
    pin = pins.reveal(jb, hq)
    r = api(frontdesk).post("/api/invoices", {**body, "pin": pin}, format="json")
    assert r.status_code == 201, r.data
    inv = Invoice.objects.get(pk=r.data["id"])
    assert inv.backdated and timezone.localtime(inv.created_at).date() == when.date()
    # a payment dated before the invoice is refused; on the day, it's dated then (PIN again)
    too_early = (when - timedelta(days=1)).isoformat()
    r = api(frontdesk).post(f"/api/invoices/{inv.pk}/pay", {"method": "CASH", "amount": str(inv.total), "paid_on": too_early,
                                                            "pin": pin}, format="json")
    assert r.status_code == 400 and r.data["code"] == "bad_date"
    r = api(frontdesk).post(f"/api/invoices/{inv.pk}/pay", {"method": "CASH", "amount": str(inv.total),
                                                            "paid_on": when.isoformat(), "pin": pin}, format="json")
    assert r.status_code == 200 and r.data["status"] == "PAID", r.data
    inv.refresh_from_db()
    assert timezone.localtime(inv.paid_at).date() == when.date()
    assert timezone.localtime(Payment.objects.get(invoice=inv).at).date() == when.date()
    # future dates are refused
    r = api(hq).post("/api/invoices", {**body, "sale_date": (timezone.now() + timedelta(days=2)).isoformat()}, format="json")
    assert r.status_code == 400 and r.data["code"] == "bad_date"
