"""Disabling an account (or 'Sign out of all devices') ends every existing sign-in."""
import pytest
from rest_framework.test import APIClient

from core.sessions import issue

pytestmark = pytest.mark.django_db


def _client(token):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return c


def test_disable_signs_out_everywhere(api, hq, cindy):
    t1, t2 = issue(cindy), issue(cindy)                  # two devices
    assert _client(t1.access_token).get("/api/me").status_code == 200
    r = api(hq).patch(f"/api/users/{cindy.pk}", {"is_active": False}, format="json")
    assert r.status_code == 200, r.data
    r = _client(t1.access_token).get("/api/me")
    assert r.status_code == 401
    assert APIClient().post("/api/auth/refresh", {"refresh": str(t2)}, format="json").status_code == 401
    # enabled again: the old sign-ins stay ended; a new sign-in works
    api(hq).patch(f"/api/users/{cindy.pk}", {"is_active": True}, format="json")
    cindy.refresh_from_db()
    assert _client(t2.access_token).get("/api/me").status_code == 401
    assert _client(issue(cindy).access_token).get("/api/me").status_code == 200


def test_sign_out_all_devices(api, hq, frontdesk, cindy):
    t = issue(cindy)
    assert api(frontdesk).post(f"/api/accounts/{cindy.pk}/sign-out", {}, format="json").status_code == 403
    assert api(hq).post(f"/api/accounts/{cindy.pk}/sign-out", {}, format="json").status_code == 200
    assert _client(t.access_token).get("/api/me").status_code == 401
    r = APIClient().post("/api/auth/refresh", {"refresh": str(t)}, format="json")
    assert r.status_code == 401
