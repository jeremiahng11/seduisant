"""One starting password for staff who haven't activated yet: changed at first sign-in, then the authenticator."""
from datetime import timedelta

import pyotp
import pytest
from django.utils import timezone

from core.models import AuditLog, Outlet, Role, User
from tests.test_mfa import PW, _code, _signin

pytestmark = pytest.mark.django_db
START = "Welcome2027"


def _new_staff(phone, role=Role.STAFF, **kw):
    return User.objects.create_user(phone, "random-temp-1", name=f"Staff {phone[-3:]}", role=role,
                                    outlet=Outlet.objects.first(), **kw)


@pytest.fixture
def no_sms(settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": False, "SMS_PROVIDER": "", "STAFF_MFA": "required"}


def test_only_staff_who_never_activated_get_the_starting_password(api, owner, hq, no_sms):
    new1, new2 = _new_staff("+60111000001"), _new_staff("+60111000002", role=Role.FRONT_DESK)
    active = _new_staff("+60111000003", role=Role.HQ_ADMIN, mfa_enabled=True)
    active_hash = active.password
    listed = {u["id"] for u in api(hq).get("/api/users/starting-password").data}
    assert {new1.pk, new2.pk} <= listed and active.pk not in listed
    assert owner.pk not in listed and hq.pk not in listed          # the Owner and the person doing it: never
    r = api(hq).post("/api/users/starting-password", {"password": START}, format="json")
    assert r.status_code == 200 and r.data["updated"] == len(listed)
    active.refresh_from_db(), owner.refresh_from_db()
    assert active.password == active_hash and not active.must_change_password       # active admin untouched
    assert not owner.must_change_password
    new1.refresh_from_db()
    assert new1.check_password(START) and new1.must_change_password
    assert new1.password_expires_at > timezone.now() + timedelta(days=6)
    log = AuditLog.objects.get(action="auth.starting_password_set")
    assert START not in str(log.after)                                              # never logged
    # weak passwords refused; front desk can't do this
    assert api(hq).post("/api/users/starting-password", {"password": "1234"}, format="json").status_code == 400
    assert api(new2).post("/api/users/starting-password", {"password": START}, format="json").status_code == 403


def test_first_sign_in_change_password_then_authenticator(api, hq, no_sms):
    s = _new_staff("+60111000010")
    api(hq).post("/api/users/starting-password", {"password": START, "user_ids": [s.pk]}, format="json")
    c = api()
    _, r = _signin(c, s.phone, password=START)
    d = r.json()
    assert r.status_code == 200 and d["password_change_required"] and "access" not in d
    weak = c.post("/api/auth/staff/new-password", {"change_token": d["change_token"], "new_password": START})
    assert weak.status_code == 400 and weak.json()["code"] == "same_password"
    r = c.post("/api/auth/staff/new-password", {"change_token": d["change_token"], "new_password": "MyOwnPass88"})
    setup = r.json()
    assert r.status_code == 200 and setup["mfa_setup_required"] and "access" not in setup
    # the token can't be used again
    again = c.post("/api/auth/staff/new-password", {"change_token": d["change_token"], "new_password": "Other1234x"})
    assert again.status_code == 401
    ok = c.post("/api/auth/mfa/confirm", {"setup_token": setup["setup_token"], "code": _code(setup["secret"])})
    assert ok.status_code == 200 and "access" in ok.json()
    s.refresh_from_db()
    assert s.check_password("MyOwnPass88") and not s.must_change_password and s.mfa_enabled
    # the starting password no longer works
    _, r = _signin(c, s.phone, password=START, code=_code(setup["secret"], 30))
    assert r.status_code == 401


def test_starting_password_expires(api, hq, no_sms):
    s = _new_staff("+60111000020")
    api(hq).post("/api/users/starting-password", {"password": START, "user_ids": [s.pk]}, format="json")
    User.objects.filter(pk=s.pk).update(password_expires_at=timezone.now() - timedelta(minutes=1))
    _, r = _signin(api(), s.phone, password=START)
    assert r.status_code == 401 and r.json()["code"] == "password_expired"


def test_admin_reset_for_active_user_asks_code_then_new_password(api, hq, no_sms):
    s = _new_staff("+60111000030")
    secret = pyotp.random_base32()
    from core.crypto import encrypt
    User.objects.filter(pk=s.pk).update(mfa_enabled=True, mfa_secret=encrypt(secret))
    assert api(hq).patch(f"/api/users/{s.pk}", {"password": "TempReset99"}, format="json").status_code == 200
    c = api()
    _, r = _signin(c, s.phone, password="TempReset99", code=_code(secret))
    d = r.json()
    assert d["password_change_required"]
    r = c.post("/api/auth/staff/new-password", {"change_token": d["change_token"], "new_password": "Fresh12345"})
    assert r.status_code == 200 and "access" in r.json()          # authenticator already done: straight in


def test_console_locks_after_wrong_passwords(api, no_sms):
    s = _new_staff("+60111000040")
    for _ in range(5):
        _signin(api(), s.phone, password="wrong-one")
    _, r = _signin(api(), s.phone, password="random-temp-1")
    assert r.status_code == 429 and r.json()["code"] == "locked"


def test_existing_staff_sign_in_unchanged(api, settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "OTP_DEV_ECHO": True, "STAFF_MFA": "required"}
    _, r = _signin(api(), "+60120000002", password=PW)
    assert r.status_code == 200 and r.json().get("mfa_setup_required")       # same as before: no password step


def test_leave_for_next_year_can_be_applied_in_december(db):
    """Late December: leave in early January used to be refused ('0 days left') until the 1 January rollover."""
    from datetime import date
    from unittest import mock
    from people.models import StaffProfile
    from workforce import services as wf
    from workforce.models import LeaveEntitlement, LeaveType
    sp = StaffProfile.objects.filter(user__is_active=True).first()
    al = LeaveType.objects.get(code="AL")
    wf.ensure_entitlements(sp, 2026)
    LeaveEntitlement.objects.filter(staff=sp, leave_type=al, year=2026).update(days=14)
    with mock.patch("workforce.services.timezone.localdate", return_value=date(2026, 12, 24)):
        wf.check_balance(sp, al, 2, date(2027, 1, 3))                       # no error
        assert LeaveEntitlement.objects.get(staff=sp, leave_type=al, year=2027).days == 14
    with mock.patch("workforce.services.timezone.localdate", return_value=date(2027, 1, 1)):
        wf.roll_over_entitlements(2027)
    assert LeaveEntitlement.objects.get(staff=sp, leave_type=al, year=2027).carried == min(
        14, al.carry_forward_days)                                          # carry added at year end
