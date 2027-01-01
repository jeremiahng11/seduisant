"""Admins delete client and staff accounts, after checking nothing is still open."""
from datetime import timedelta

import pytest
from django.utils import timezone

from core.models import Role, User
from people.models import Client

pytestmark = pytest.mark.django_db


def _client(phone, code):
    u = User.objects.create(phone=phone, name=f"Del {code}", role=Role.CLIENT)
    return Client.objects.create(user=u, code=code)


def test_only_admins(api, frontdesk, manager, hq):
    c = _client("+60199990001", "DEL1")
    assert api(frontdesk).get(f"/api/accounts/{c.user_id}/delete").status_code == 403
    assert api(manager).post(f"/api/accounts/{c.user_id}/delete", {}, format="json").status_code == 403
    r = api(hq).post(f"/api/accounts/{c.user_id}/delete", {"reason": "duplicate"}, format="json")
    assert r.status_code == 200 and r.data["result"] == "deleted"
    assert not User.objects.filter(phone="+60199990001").exists()


def test_blocked_while_open_then_closed_with_history(api, frontdesk, hq, jb, svc):
    c = _client("+60199990002", "DEL2")
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": c.pk, "lines": [
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]}, format="json").data
    chk = api(hq).get(f"/api/accounts/{c.user_id}/delete").data
    assert chk["blockers"] and "unpaid invoice" in chk["blockers"][0]
    r = api(hq).post(f"/api/accounts/{c.user_id}/delete", {}, format="json")
    assert r.status_code == 400 and r.data["code"] == "cannot_delete"
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    # the treatment she bought (no booking yet) waits in her balance: still blocked until it's used
    chk = api(hq).get(f"/api/accounts/{c.user_id}/delete").data
    assert any("treatment session" in b for b in chk["blockers"]), chk
    from people.models import PackageBalance
    PackageBalance.objects.filter(client=c).update(sessions_left=0)
    r = api(hq).post(f"/api/accounts/{c.user_id}/delete", {}, format="json")
    assert r.status_code == 200 and r.data["result"] == "closed", r.data
    u = User.objects.get(pk=c.user_id)
    assert not u.is_active and u.deleted_at and u.phone.startswith("~del") and u.name == "Del DEL2"
    assert api(hq).get(f"/api/clients?q=DEL2").data["results"] == [] if isinstance(api(hq).get("/api/clients?q=DEL2").data, dict) \
        else not api(hq).get("/api/clients?q=DEL2").data
    # the number is free for a new account
    User.objects.create(phone="+60199990002", name="New person", role=Role.CLIENT)


def test_staff_with_upcoming_appointment_is_blocked(api, hq, cindy, tess, jb, svc):
    from bookings.models import Appointment
    start = (timezone.now() + timedelta(days=3)).replace(minute=0, second=0, microsecond=0)
    Appointment.objects.create(code="ADELTEST", client=tess.client, outlet=jb, therapist=cindy.staff_profile, start=start,
                               end=start + timedelta(hours=1), status="CONFIRMED")
    chk = api(hq).get(f"/api/accounts/{cindy.pk}/delete").data
    assert any("assigned to her" in b for b in chk["blockers"]), chk
    assert api(hq).post(f"/api/accounts/{cindy.pk}/delete", {}, format="json").status_code == 400


def test_owner_and_self_protected(api, owner, hq):
    assert api(hq).get(f"/api/accounts/{owner.pk}/delete").status_code == 400
    assert api(hq).post(f"/api/accounts/{hq.pk}/delete", {}, format="json").status_code == 400


def test_resignation(api, hq, manager, wendy, jb):
    from datetime import date
    from people.models import Shift
    from core.user_delete import deactivate_leavers
    sp = wendy.staff_profile
    last = timezone.localdate() + timedelta(days=5)
    Shift.objects.update_or_create(staff=sp, date=last + timedelta(days=2), defaults=dict(outlet=jb, kind="WORK", start="10:00", end="19:00"))
    assert api(manager).post(f"/api/accounts/{wendy.pk}/resign", {"last_day": last.isoformat()}, format="json").status_code == 403
    r = api(hq).post(f"/api/accounts/{wendy.pk}/resign", {"last_day": last.isoformat(), "note": "resigned"}, format="json")
    assert r.status_code == 200 and r.data["active"] and r.data["roster_days_removed"] >= 1, r.data
    assert not Shift.objects.filter(staff=sp, date__gt=last).exists()
    deactivate_leavers()
    wendy.refresh_from_db()
    assert wendy.is_active                                     # still working until her last day
    sp.last_day = timezone.localdate() - timedelta(days=1)
    sp.save()
    deactivate_leavers()
    wendy.refresh_from_db()
    assert not wendy.is_active
    # withdrawn: she can sign in again
    api(hq).post(f"/api/accounts/{wendy.pk}/resign", {"last_day": None}, format="json")
    wendy.refresh_from_db()
    assert wendy.is_active


def test_leaver_still_in_payroll_for_last_month(db, owner, wendy):
    from compensation.models import SalaryProfile, Payslip
    from compensation import payroll
    from decimal import Decimal
    sp = wendy.staff_profile
    SalaryProfile.objects.update_or_create(staff=sp, defaults={"basic": Decimal("2000")})
    today = timezone.localdate()
    sp.last_day = today.replace(day=1)
    sp.save()
    wendy.is_active = False
    wendy.save()
    payroll.run(today.year, today.month, owner)
    assert Payslip.objects.filter(staff=sp, year=today.year, month=today.month).exists()
