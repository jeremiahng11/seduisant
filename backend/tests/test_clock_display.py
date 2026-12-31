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
    # HQ changes the password: every tablet has to enter the new one
    api(owner).put("/api/settings/clock-display", {"password": "NewPass99"}, format="json")
    assert anon.get("/api/clock-display/qr", {"outlet": jb.pk}, HTTP_X_CLOCK_DISPLAY=tok).status_code == 401
    # switched off
    api(owner).put("/api/settings/clock-display", {"password": ""}, format="json")
    assert anon.post("/api/clock-display/unlock", {"password": "NewPass99"}, format="json").data["code"] == "display_off"
