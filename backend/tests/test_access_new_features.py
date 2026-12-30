"""Access control for the recent features: who may and may not use each endpoint."""
import io

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db

Y = timezone.localdate().year


@pytest.mark.parametrize("method,url,body,allowed,denied", [
    ("get", "/api/payment-types?all=1", None, ["owner", "hq"], []),                       # list is open to staff (active only)
    ("post", "/api/payment-types", {"name": "X PAY", "kind": "EWALLET"}, ["owner", "hq"], ["manager", "frontdesk", "cindy", "accounts", "hr"]),
    ("post", "/api/banks", {"name": "Test Bank"}, ["owner", "hq"], ["manager", "frontdesk", "cindy", "accounts", "hr"]),
    ("get", "/api/hr/leave-template", None, ["owner", "hq", "hr"], ["manager", "frontdesk", "cindy", "accounts"]),
    ("post", "/api/hr/leave-reset", {"all": True, "confirm": "RESET"}, ["owner", "hq", "hr"], ["manager", "frontdesk", "cindy", "accounts"]),
    ("post", "/api/payroll/mark-paid", {"year": Y, "month": 1, "method": "BANK"}, [], ["hq", "hr", "manager", "frontdesk", "cindy", "accounts"]),
    ("get", f"/api/payroll/summary?year={Y}&month=1&export=csv&list=payment", None, ["owner"], ["hq", "hr", "manager", "frontdesk", "cindy", "accounts"]),
    ("get", "/api/clients/legacy-consultants", None, ["owner", "hq", "manager"], ["frontdesk", "cindy", "accounts", "hr"]),
    ("get", "/api/clients/owing", None, ["owner", "hq", "manager", "frontdesk", "accounts"], []),
])
def test_matrix(request, api, method, url, body, allowed, denied):
    for who in allowed:
        r = getattr(api(request.getfixturevalue(who)), method)(url, body, format="json") if body else getattr(api(request.getfixturevalue(who)), method)(url)
        assert r.status_code < 403 or r.status_code == 400, (who, url, r.status_code)
    for who in denied:
        r = getattr(api(request.getfixturevalue(who)), method)(url, body, format="json") if body else getattr(api(request.getfixturevalue(who)), method)(url)
        assert r.status_code == 403, (who, url, r.status_code)


def test_leave_import_denied_for_outlet_manager(api, manager):
    r = api(manager).post("/api/hr/leave-import", {"file": io.BytesIO(b"x")}, format="multipart")
    assert r.status_code == 403


def test_manager_links_only_own_outlet(api, manager, tess, cindy):
    """An outlet manager can't link clients to staff of another outlet."""
    from core.models import Outlet
    from people.models import StaffProfile
    c = tess.client
    type(c).objects.filter(pk=c.pk).update(consultant=None, legacy_consultant="SOMEONE OLD", home_outlet=manager.outlet)
    other = StaffProfile.objects.exclude(user__outlet=manager.outlet).filter(user__is_active=True).first()
    if other is None:
        pytest.skip("no staff at another outlet in fixtures")
    r = api(manager).post("/api/clients/legacy-consultants", {"links": [{"name": "SOMEONE OLD", "staff_id": other.pk}]}, format="json")
    assert r.status_code == 403
    assert Outlet.objects.exists()


def test_front_desk_has_outlet_attendance(api, frontdesk):
    assert api(frontdesk).get("/api/attendance/day").status_code == 200
    assert api(frontdesk).get("/api/attendance/whos-in").status_code == 200
