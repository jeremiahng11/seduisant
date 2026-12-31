"""Public clock-in display (/clock-display): unlocked with a password HQ sets; no staff account signed in."""
import pytest
from rest_framework.test import APIClient

from core.models import AuditLog, SystemSetting

pytestmark = pytest.mark.django_db


def test_clock_display_password_outlet_and_qr(api, owner, frontdesk, jb):
    anon = APIClient()
    r = anon.post("/api/clock-display/unlock", {"password": "anything"}, format="json")
    assert r.status_code == 400 and r.data["code"] == "display_off"
    assert api(frontdesk).put("/api/settings/clock-display", {"password": "secret1"}, format="json").status_code == 403
    assert api(owner).put("/api/settings/clock-display", {"password": "123"}, format="json").status_code == 400
    r = api(owner).put("/api/settings/clock-display", {"password": "Front#2027"}, format="json")
    assert r.status_code == 200 and r.data["enabled"] is True
    stored = SystemSetting.objects.get(key="CLOCK_DISPLAY_PASSWORD").value
    assert "Front#2027" not in str(stored)
    assert not AuditLog.objects.filter(action="settings.clock_display", after__icontains="Front#2027").exists()
    # wrong password, no token
    assert anon.post("/api/clock-display/unlock", {"password": "nope"}, format="json").data["code"] == "wrong_password"
    assert anon.get("/api/clock-display/qr", {"outlet": jb.pk}).status_code == 401
    # right password -> outlets -> live code for the chosen outlet
    r = anon.post("/api/clock-display/unlock", {"password": "Front#2027"}, format="json")
    assert r.status_code == 200 and any(o["id"] == jb.pk for o in r.data["outlets"])
    tok = r.data["token"]
    q = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok)
    assert q.status_code == 200 and q.data["outlet_name"] == jb.name
    from workforce.services import kiosk_token_valid
    assert kiosk_token_valid(jb.pk, q.data["token"])
    # changing the password doesn't log out tablets already showing the code (only new unlocks need it)
    api(owner).put("/api/settings/clock-display", {"password": "NewPass99"}, format="json")
    assert anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok).status_code == 200
    assert anon.post("/api/clock-display/unlock", {"password": "Front#2027"}, format="json").data["code"] == "wrong_password"
    # switched off: the tablet waits, still logged in, and carries on when it's back on
    api(owner).put("/api/settings/clock-display", {"password": ""}, format="json")
    r = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok)
    assert r.status_code == 503 and r.data["code"] == "display_off"
    assert anon.post("/api/clock-display/unlock", {"password": "NewPass99"}, format="json").data["code"] == "display_off"
    api(owner).put("/api/settings/clock-display", {"password": "Again123"}, format="json")
    assert anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok).status_code == 200
    # HQ logs out every display by hand
    assert api(owner).put("/api/settings/clock-display", {"logout_all": True}, format="json").data["logged_out"]
    r = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok)
    assert r.status_code == 401 and r.data["code"] == "display_locked"
    assert AuditLog.objects.filter(action="settings.clock_display_logout_all").exists()


def test_display_unlock_renews_itself(api, owner, jb):
    import time
    from unittest import mock
    from django.core import signing
    anon = APIClient()
    api(owner).put("/api/settings/clock-display", {"password": "Front#2027"}, format="json")
    tok = anon.post("/api/clock-display/unlock", {"password": "Front#2027"}, format="json").data["token"]
    q = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok)
    assert "display_token" not in q.data           # fresh: nothing to renew
    later = time.time() + 8 * 24 * 3600
    with mock.patch("time.time", return_value=later):
        q = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok)
    assert q.status_code == 200 and q.data.get("display_token")
    assert signing.loads(q.data["display_token"], salt="clock-display")["t"] >= int(later) - 1
    # a token from before this change (no time in it) still works and is renewed
    old = signing.dumps({"v": signing.loads(tok, salt="clock-display")["v"]}, salt="clock-display")
    q = anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=old)
    assert q.status_code == 200 and q.data.get("display_token")


def test_phones_waiting_list_is_not_lost_among_approved_phones(api, owner, cindy):
    from core.models import User
    from workforce.models import Device
    # lots of approved phones (other staff), then one new phone waiting
    for i in range(230):
        u = User.objects.create_user(f"+6011999{i:05d}", name=f"Staff {i}", role="STAFF")
        Device.objects.create(user=u, device_hash=f"h{i}", label="First phone", approved=True)
    Device.objects.create(user=cindy, device_hash="new-one", label="New phone", approved=False)
    rows = api(owner).get("/api/devices", {"waiting": 1, "limit": 200}).data["results"]
    assert [r["user"] for r in rows] == [cindy.pk]
