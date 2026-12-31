"""Staff who work at 2–3 outlets: a main outlet plus the outlets she also works at."""
from datetime import time, timedelta

import pytest
from django.utils import timezone

from core.models import Outlet

pytestmark = pytest.mark.django_db


def test_also_works_at(api, hq, cindy, jb):
    other = Outlet.objects.exclude(pk=jb.pk).first()
    ids = lambda o: [x["id"] for x in (lambda d: d["results"] if isinstance(d, dict) else d)(api(hq).get("/api/staff", {"outlet": o.pk, "limit": 200}).data)]  # noqa: E731
    sp = cindy.staff_profile
    assert sp.pk not in ids(other)
    r = api(hq).patch(f"/api/users/{cindy.pk}", {"other_outlets": [other.pk, jb.pk]}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["other_outlets"] == [other.pk]           # her main outlet isn't repeated
    assert sp.pk in ids(other) and sp.pk in ids(jb)
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="user.update", entity_id=str(cindy.pk)).last().after["also_works_at"] == [other.name]


def test_rostered_elsewhere_shows_on_both_rosters(api, hq, cindy, jb):
    from people.models import Shift
    other = Outlet.objects.exclude(pk=jb.pk).first()
    day = timezone.localdate() + timedelta(days=2)
    Shift.objects.update_or_create(staff=cindy.staff_profile, date=day, defaults=dict(outlet=other, kind="WORK", start=time(10), end=time(19), published=True))
    rows = api(hq).get("/api/shifts", {"at": jb.pk, "date__gte": day.isoformat(), "date__lte": day.isoformat(), "limit": 500}).data
    rows = rows["results"] if isinstance(rows, dict) else rows
    mine = [x for x in rows if x["staff"] == cindy.staff_profile.pk]
    assert mine and mine[0]["outlet_name"] == other.name
    # and she counts as working at the other outlet that week
    staff = api(hq).get("/api/staff", {"outlet": other.pk, "limit": 200}).data
    staff = staff["results"] if isinstance(staff, dict) else staff
    assert cindy.staff_profile.pk in [x["id"] for x in staff]
