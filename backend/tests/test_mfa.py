"""Authenticator-app MFA for the staff console."""
import time

import pyotp
import pytest

from core.models import AuditLog, User

pytestmark = pytest.mark.django_db
PW = "Seduisant#2026"


def _code(secret, offset=0):
    return pyotp.TOTP(secret).at(int(time.time()) + offset)


def _signin(c, phone, password=PW, code=None):
    r = c.post("/api/auth/otp/request", {"phone": phone, "console": True}, format="json").json()
    body = {"phone": phone, "password": password, "console": True}
    if r["method"] == "sms":
        body["code"] = r["dev_code"]
    elif code:
        body["code"] = code
    return r, c.post("/api/auth/otp/verify", body, format="json")


def test_first_sign_in_sets_up_authenticator_then_it_is_required(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": True, "STAFF_MFA": "required"}
    c = api()
    first, r = _signin(c, "+60120000002")
    assert first["method"] == "sms" and r.status_code == 200
    setup = r.json()
    assert setup["mfa_setup_required"] and "access" not in setup and setup["otpauth"].startswith("otpauth://totp/")
    bad = c.post("/api/auth/mfa/confirm", {"setup_token": setup["setup_token"], "code": "000000"}, format="json")
    assert bad.status_code == 401
    ok = c.post("/api/auth/mfa/confirm", {"setup_token": setup["setup_token"], "code": _code(setup["secret"])}, format="json")
    assert ok.status_code == 200 and ok.json()["user"]["mfa_enabled"] and "access" in ok.json()
    assert AuditLog.objects.filter(action="mfa.enabled").exists()

    # next sign-in: authenticator code, no SMS
    req, r = _signin(c, "+60120000002", code=_code(setup["secret"], 30))
    assert req["method"] == "totp" and "dev_code" not in req
    assert r.status_code == 200 and "access" in r.json()
    # the same code can't be used twice
    _, again = _signin(c, "+60120000002", code=_code(setup["secret"], 30))
    assert again.status_code == 401 and again.json()["code"] == "mfa_wrong"


def test_wrong_password_is_refused_before_anything_else(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": True}
    _, r = _signin(api(), "+60120000002", password="nope")
    assert r.status_code == 401 and r.json()["code"] == "password_wrong"


def test_without_sms_gateway_password_then_setup(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": False, "SMS_PROVIDER": "", "STAFF_MFA": "required"}
    req, r = _signin(api(), "+60120000003")
    assert req["method"] == "password" and r.json().get("mfa_setup_required")


def test_mfa_optional_mode_signs_in_without_setup(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": True, "STAFF_MFA": "optional"}
    _, r = _signin(api(), "+60120000004")
    assert r.status_code == 200 and "access" in r.json()


def test_hq_resets_staff_authenticator_but_not_the_owners(api, hq, owner, cindy):
    User.objects.filter(pk=cindy.pk).update(mfa_enabled=True, mfa_secret="x")
    assert api(hq).post(f"/api/users/{cindy.pk}/reset-mfa").status_code == 200
    cindy.refresh_from_db()
    assert not cindy.mfa_enabled and AuditLog.objects.filter(action="mfa.reset").exists()
    assert api(hq).post(f"/api/users/{owner.pk}/reset-mfa").status_code == 403
    assert api(owner).post(f"/api/users/{owner.pk}/reset-mfa").status_code == 200


def test_client_app_still_uses_sms_only(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": True, "STAFF_MFA": "required"}
    c = api()
    r = c.post("/api/auth/otp/request", {"phone": "+60123381029"}, format="json").json()
    v = c.post("/api/auth/otp/verify", {"phone": "+60123381029", "code": r["dev_code"]}, format="json")
    assert v.status_code == 200 and v.json()["user"]["role"] == "CLIENT"
