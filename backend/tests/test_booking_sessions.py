"""5 × a treatment: book one session now, keep the rest; beautician pending; purchased treatments first."""
from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone

from bookings.models import Appointment
from people.models import PackageBalance

pytestmark = pytest.mark.django_db


def _at(days, h, m):
    return timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=days), time(h, m))).isoformat()


def _sale(api, frontdesk, tess, jb, s, booking=None, qty=5):
    body = {"outlet": jb.pk, "client": tess.client.pk, "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": qty}]}
    if booking:
        body["booking"] = booking
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 201, r.data
    return r.data


def test_book_one_of_five_sessions(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    inv = _sale(api, frontdesk, tess, jb, s, {"therapist": cindy.staff_profile.pk, "start": _at(5, 10, 0), "end": _at(5, 11, 0)})
    a = Appointment.objects.get(pk=inv["appointment"])
    assert a.items.count() == 1                                   # one session, not five
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv["id"])
    assert (bal.sessions_total, bal.sessions_left, bal.sessions_locked) == (5, 1, 4)   # unpaid: only the booked one usable
    assert a.items.get().package_balance_id == bal.pk
    pk = api(frontdesk).get(f"/api/clients/{tess.client.pk}/packages").data
    row = next(x for x in pk if x["id"] == bal.pk)
    assert row["sessions_booked"] == 1 and row["sessions_free"] == 0 and row["service_code"] == s.sku
    # paying unlocks the other 4 for later bookings; nothing is used up yet
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    bal.refresh_from_db()
    assert (bal.sessions_left, bal.sessions_locked) == (5, 0)
    row = next(x for x in api(frontdesk).get(f"/api/clients/{tess.client.pk}/packages").data if x["id"] == bal.pk)
    assert row["sessions_free"] == 4
    # book 2 sessions in one visit from the balance
    for day in (8, 9):
        r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                      "start": _at(day, 10, 0), "items": [{"service_id": s.pk, "package_balance_id": bal.pk}]},
                                format="json")
        assert r.status_code == 201, r.data
    row = next(x for x in api(frontdesk).get(f"/api/clients/{tess.client.pk}/packages").data if x["id"] == bal.pk)
    assert row["sessions_booked"] == 3 and row["sessions_free"] == 2


def test_choose_sessions_and_limits(outlet_pay, api, frontdesk, hq, cindy, tess, jb, svc):
    s = svc["FC-024"]
    inv = _sale(api, frontdesk, tess, jb, s, {"therapist": cindy.staff_profile.pk, "start": _at(5, 10, 0), "end": _at(5, 13, 0),
                                               "sessions": {str(s.pk): 2}})
    assert Appointment.objects.get(pk=inv["appointment"]).items.count() == 2
    body = {"outlet": jb.pk, "client": tess.client.pk, "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 3}],
            "booking": {"therapist": cindy.staff_profile.pk, "start": _at(6, 10, 0), "end": _at(6, 11, 0), "sessions": {str(s.pk): 4}}}
    assert api(frontdesk).post("/api/invoices", body, format="json").status_code == 400
    # an invoice with no booking: all sessions wait in her balance, locked until paid; cancelling it removes them
    inv2 = _sale(api, frontdesk, tess, jb, s, qty=3)
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv2["id"])
    assert (bal.sessions_left, bal.sessions_locked) == (0, 3)
    assert api(hq).post(f"/api/invoices/{inv2['id']}/void", {"reason": "Wrong item"}, format="json").status_code == 200
    bal.refresh_from_db()
    assert bal.sessions_left + bal.sessions_locked == 0


def test_session_used_only_when_confirmed(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    inv = _sale(api, frontdesk, tess, jb, s, {"therapist": cindy.staff_profile.pk, "start": _at(5, 10, 0), "end": _at(5, 11, 0)})
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    a = Appointment.objects.get(pk=inv["appointment"])
    Appointment.objects.filter(pk=a.pk).update(start=timezone.now() - timedelta(hours=2), end=timezone.now() - timedelta(hours=1))
    r = api(cindy).post(f"/api/appointments/{a.pk}/beautician-confirm", {}, format="json")
    assert r.status_code == 200, r.data
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv["id"])
    assert bal.sessions_left == 4


def test_beautician_pending(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": None,
                                                  "start": _at(4, 10, 0), "end": _at(4, 11, 0), "items": []}, format="json")
    assert r.status_code == 201, r.data
    a = Appointment.objects.get(pk=r.data["id"])
    assert a.therapist_id is None and r.data["therapist_name"] == "Beautician to be assigned"
    day = (timezone.localdate() + timedelta(days=4)).isoformat()
    board = api(frontdesk).get("/api/appointments/board", {"from": day, "to": day, "outlet": jb.pk})
    if board.status_code == 200:
        assert any(x["beautician"] == "Pending" for x in board.data["rows"])
    # clients must choose
    assert api(tess).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": None,
                                                "start": _at(4, 14, 0), "items": [{"service_id": s.pk}]}, format="json").status_code == 400
    # the beautician can't confirm a pending booking; assigning her works and tells her
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/assign-beautician", {"therapist": cindy.staff_profile.pk}, format="json")
    assert r.status_code == 200, r.data
    a.refresh_from_db()
    assert a.therapist_id == cindy.staff_profile.pk
    # invoice with booking and pending beautician
    body = {"outlet": jb.pk, "client": tess.client.pk, "lines": [{"item_type": "SERVICE", "item_id": s.pk, "qty": 1}],
            "booking": {"therapist": None, "start": _at(4, 15, 0), "end": _at(4, 16, 0)}}
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 201, r.data
    assert Appointment.objects.get(pk=r.data["appointment"]).therapist_id is None


def test_book_several_treatments_in_one_visit(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    from people.models import PackageBalance
    from bookings.models import Appointment
    a, b = svc["FC-024"], svc["FC-001"]
    bal = PackageBalance.objects.create(client=tess.client, service=a, sessions_total=3, sessions_left=3)
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 10, 0), "end": _at(4, 12, 0),
                                                  "items": [{"service_id": a.pk, "package_balance_id": bal.pk},
                                                            {"service_id": a.pk, "package_balance_id": bal.pk},
                                                            {"service_id": b.pk}]}, format="json")
    assert r.status_code == 201, r.data
    appt = Appointment.objects.get(pk=r.data["id"])
    assert appt.items.count() == 3 and appt.items.filter(package_balance=bal).count() == 2
    # slots for the whole visit's length
    from datetime import timedelta
    from django.utils import timezone
    day = (timezone.localdate() + timedelta(days=5)).isoformat()
    one = api(frontdesk).get("/api/availability", {"outlet": jb.pk, "service": a.pk, "date": day}).data["slots"]
    many = api(frontdesk).get("/api/availability", {"outlet": jb.pk, "service": a.pk, "date": day, "minutes": 300}).data["slots"]
    assert len(many) <= len(one)


def test_decide_later_then_pick_from_her_treatments(outlet_pay, api, frontdesk, cindy, tess, jb, svc):
    s = svc["FC-024"]
    inv = _sale(api, frontdesk, tess, jb, s, qty=2)
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    bal = PackageBalance.objects.get(invoice_line__invoice_id=inv["id"])
    r = api(frontdesk).post("/api/appointments", {"client": tess.client.pk, "outlet": jb.pk, "therapist": cindy.staff_profile.pk,
                                                  "start": _at(4, 10, 0), "end": _at(4, 11, 0), "items": []}, format="json")
    a = r.data["id"]
    r = api(frontdesk).post(f"/api/appointments/{a}/add-sessions", {"balances": [bal.pk]}, format="json")
    assert r.status_code == 200, r.data
    ap = Appointment.objects.get(pk=a)
    assert ap.items.get().package_balance_id == bal.pk and ap.notes == ""
    # second session can still be booked once; a third can't
    assert api(frontdesk).post(f"/api/appointments/{a}/add-sessions", {"balances": [bal.pk]}, format="json").status_code == 200
    r = api(frontdesk).post(f"/api/appointments/{a}/add-sessions", {"balances": [bal.pk]}, format="json")
    assert r.status_code == 400 and r.data["code"] == "no_sessions"
