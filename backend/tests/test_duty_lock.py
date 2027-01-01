"""Outlet staff and managers use client data, bookings and sales only while clocked in; admins can exempt people."""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import AccessGroup
from core.sessions import issue
from workforce.models import ClockEvent

pytestmark = pytest.mark.django_db


def _c(user):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {issue(user).access_token}")
    return c


def _clock(user, kind, jb):
    ClockEvent.objects.create(staff=user.staff_profile, outlet=jb, kind=kind, at=timezone.now(), result="ACCEPTED", checks={})


def test_locked_until_clock_in(cindy, manager, jb):
    ClockEvent.objects.filter(staff=cindy.staff_profile).delete()
    c = _c(cindy)
    r = c.get("/api/clients")
    assert r.status_code == 403 and r.data["code"] == "off_duty"
    assert c.get("/api/appointments").status_code == 403
    assert c.get("/api/me").status_code == 200                       # still her own things
    assert c.get("/api/leave?mine=1").status_code == 200
    assert c.get("/api/attendance/mine?days=14").status_code == 200
    _clock(cindy, "IN", jb)
    assert c.get("/api/clients").status_code == 200
    _clock(cindy, "BREAK_START", jb)
    assert c.get("/api/clients").status_code == 200                  # a break still counts
    _clock(cindy, "OUT", jb)
    assert c.get("/api/clients").status_code == 403
    # managers too
    ClockEvent.objects.filter(staff=manager.staff_profile).delete()
    assert _c(manager).get("/api/invoices").status_code == 403


def test_always_on_group_and_hq_not_affected(cindy, hq):
    ClockEvent.objects.filter(staff=cindy.staff_profile).delete()
    g = AccessGroup.objects.get(name="Always on (no clock-in)")
    g.members.add(cindy)
    assert _c(cindy).get("/api/clients").status_code == 200
    assert _c(hq).get("/api/clients").status_code == 200


def test_me_says_locked(cindy, jb):
    ClockEvent.objects.filter(staff=cindy.staff_profile).delete()
    c = _c(cindy)
    assert c.get("/api/me").data["duty_locked"] is True
    _clock(cindy, "IN", jb)
    assert c.get("/api/me").data["duty_locked"] is False
