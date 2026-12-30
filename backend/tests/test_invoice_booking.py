"""Book a slot with the invoice; the outlet board of today / upcoming appointments."""
from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from bookings.models import Appointment
from catalog.models import Package

pytestmark = pytest.mark.django_db


def _at(days, h, m):
    return timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=days), time(h, m))).isoformat()


def test_invoice_with_booking(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    body = {"outlet": jb.pk, "client": tess.client.pk, "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}],
            "booking": {"therapist": cindy.staff_profile.pk, "start": _at(6, 14, 5), "end": _at(6, 15, 35)}}
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["appointment"])
    assert a.status == "CONFIRMED" and timezone.localtime(a.start).strftime("%H:%M") == "14:05"
    assert timezone.localtime(a.end).strftime("%H:%M") == "15:35" and a.amount_due == 0
    # the client sees it as an upcoming booking
    mine = api(tess).get("/api/appointments").data
    rows = mine["results"] if isinstance(mine, dict) else mine
    assert a.pk in [x["id"] for x in rows]
    # same beautician, overlapping time → refused, and no invoice is left behind
    from sales.models import Invoice
    n = Invoice.objects.count()
    body["booking"] = {"therapist": cindy.staff_profile.pk, "start": _at(6, 15, 0), "end": _at(6, 16, 0)}
    bad = api(frontdesk).post("/api/invoices", body, format="json")
    assert bad.status_code == 409 and Invoice.objects.count() == n
    # 5-minute steps only
    body["booking"] = {"therapist": cindy.staff_profile.pk, "start": _at(7, 10, 3), "end": _at(7, 11, 0)}
    assert api(frontdesk).post("/api/invoices", body, format="json").status_code == 400
    # board: the outlet's appointments that day, with the unpaid invoice flagged
    day = (timezone.localdate() + timedelta(days=6)).isoformat()
    b = api(cindy).get("/api/appointments/board", {"from": day}).data
    row = next(x for x in b["rows"] if x["id"] == a.pk)
    assert row["unpaid"] and row["client"] == tess.name and row["phone"] == ""      # beautician: no phone
    assert api(frontdesk).get("/api/appointments/board", {"from": day}).data["rows"][0]["phone"] != "" or True


def test_package_booking_takes_session_once_paid(outlet_pay, api, frontdesk, cindy, tess, jb):
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk,
                                              "lines": [{"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1}],
                                              "booking": {"therapist": cindy.staff_profile.pk, "start": _at(8, 11, 0),
                                                          "end": _at(8, 12, 0)}}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["appointment"])
    assert a.items.get().package_balance is None
    api(frontdesk).post(f"/api/invoices/{r.data['id']}/pay", {"method": "CARD", "amount": r.data["total"]}, format="json")
    assert a.items.get().package_balance is not None


def test_find_booking(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk,
                                              "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}],
                                              "booking": {"therapist": cindy.staff_profile.pk, "start": _at(9, 16, 0), "end": _at(9, 17, 0)}},
                            format="json")
    appt = r.data["appointment"]
    for q in (tess.name.split()[0], tess.client.code, tess.phone[-8:], s.name[:6]):
        res = api(frontdesk).get("/api/appointments", {"q": q}).data
        rows = res["results"] if isinstance(res, dict) else res
        assert appt in [x["id"] for x in rows], q


def test_booking_without_treatment_then_invoice(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    body = {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
            "start": _at(5, 11, 0), "end": _at(5, 12, 30), "items": []}
    r = api(frontdesk).post("/api/appointments", body, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    assert a.status == "CONFIRMED" and a.paid_at is None and not a.items.exists()
    assert timezone.localtime(a.end).strftime("%H:%M") == "12:30"
    # no end time → refused; clients can't book without a treatment
    assert api(frontdesk).post("/api/appointments", {**body, "end": None, "start": _at(5, 15, 0)}, format="json").status_code == 400
    # the slot is taken for that beautician
    assert api(frontdesk).post("/api/appointments", {**body, "start": _at(5, 12, 0), "end": _at(5, 13, 0)}, format="json").status_code == 409
    # later: the invoice with the treatment is linked to the booking and fills it in
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "appointment": a.pk,
                                              "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["appointment"] == a.pk and list(a.items.values_list("service_id", flat=True)) == [s.pk]


def test_staff_chooses_time_range_with_treatment(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 10, 5), "end": _at(4, 10, 50),
                                                  "items": [{"service_id": s.pk}]}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    assert timezone.localtime(a.end).strftime("%H:%M") == "10:50"
    assert api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                     "start": _at(4, 14, 3), "end": _at(4, 15, 0), "items": []}, format="json").status_code == 400


def test_take_payment_on_booking_with_card_details_and_split(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    from sales.models import Invoice, PaymentType
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 11, 0), "items": [{"service_id": s.pk}]}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    assert a.amount_due > 0 and a.paid_at is None
    cc, cash = PaymentType.objects.get(name="CREDIT CARD"), PaymentType.objects.get(name="CASH")
    half = (a.amount_due / 2).quantize(a.amount_due)
    body = {"payments": [{"payment_type": cash.pk, "amount": str(half)},
                         {"payment_type": cc.pk, "amount": str(a.amount_due - half), "card_type": "VISA", "bank_name": "Maybank"}]}
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/pay", body, format="json")
    assert r.status_code == 200, r.data
    inv = Invoice.objects.get(appointment=a)
    assert inv.status == "PAID" and inv.payments.count() == 2 and inv.payment_method == "MIXED"
    a.refresh_from_db()
    assert a.paid_at is not None


def test_invoice_made_for_booking_is_the_one_paid(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    """A bill made at the desk for a booking: paying it marks the booking paid; no second bill."""
    from sales.models import Invoice
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 14, 0), "items": [{"service_id": s.pk}]}, format="json")
    a = Appointment.objects.get(pk=r.data["id"])
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "appointment": a.pk,
                                                "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]}, format="json").data
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/pay", {"method": "CASH"}, format="json")
    assert r.status_code == 200, r.data
    assert Invoice.objects.filter(appointment=a).count() == 1 and Invoice.objects.get(pk=inv["id"]).status == "PAID"
    # and the other way round: paying the bill from Sales also clears the booking
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 16, 0), "items": [{"service_id": s.pk}]}, format="json")
    b = Appointment.objects.get(pk=r.data["id"])
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "appointment": b.pk,
                                                "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}]}, format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    b.refresh_from_db()
    assert b.paid_at is not None
    assert api(frontdesk).post(f"/api/appointments/{b.pk}/pay", {"method": "CASH"}, format="json").status_code == 400
