"""The clock-in QR changes every minute and only that minute's code works."""
import pytest

from workforce import services

pytestmark = pytest.mark.django_db


def test_qr_valid_for_the_current_minute_only(monkeypatch, jb):
    t = 1_800_000_000 - (1_800_000_000 % 30) + 15          # 15 s into a 30 s window
    monkeypatch.setattr(services.time, "time", lambda: t)
    tok = services.kiosk_token(jb.pk)
    assert services.kiosk_token_valid(jb.pk, tok)
    monkeypatch.setattr(services.time, "time", lambda: t + 16)          # 1 s into the next window: grace
    assert services.kiosk_token_valid(jb.pk, tok)
    monkeypatch.setattr(services.time, "time", lambda: t + 25)          # 10 s into the next window: expired
    assert not services.kiosk_token_valid(jb.pk, tok)
    assert services.kiosk_token(jb.pk) != tok


def _approve_phone(user, device="phone-1"):
    from workforce.models import Device
    from workforce.services import device_hash
    Device.objects.update_or_create(user=user, device_hash=device_hash(device), defaults={"approved": True, "label": "x"})


def test_manager_scans_staff_qr(api, manager, wendy, cindy, monkeypatch):
    from workforce.models import ClockEvent
    c = api(wendy)
    from core.models import Outlet
    from django.utils import timezone
    # once she has clocked in from her own phone, the code only shows there
    ClockEvent.objects.create(staff=wendy.staff_profile, outlet=Outlet.objects.first(), kind="IN", result="ACCEPTED",
                              at=timezone.now() - timezone.timedelta(days=3), checks={"device": {"ok": True}})
    assert c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="other").status_code == 403       # not her phone
    _approve_phone(wendy)
    r = c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="phone-1")
    assert r.status_code == 200 and r.data["valid_for"] == 30 and r.data["next"] == "IN"
    tok = r.data["token"]
    s = api(manager).post("/api/attendance/scan", {"token": tok}, format="json")
    assert s.status_code == 201, s.data
    assert s.data["kind"] == "IN" and s.data["staff"] == wendy.name
    ev = ClockEvent.objects.filter(staff=wendy.staff_profile).latest("at")
    assert ev.result == "ACCEPTED" and "scanned_by" in ev.checks
    # the same code can't be used twice
    assert api(manager).post("/api/attendance/scan", {"token": tok}, format="json").data["code"] == "bad_code"
    # next code clocks her out
    tok2 = c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="phone-1").data["token"]
    r2 = api(manager).post("/api/attendance/scan", {"token": tok2}, format="json")
    assert r2.status_code == 201, r2.data
    assert r2.data["kind"] == "OUT"
    # a beautician can't scan
    tok3 = c.get("/api/attendance/my-qr", HTTP_X_DEVICE_ID="phone-1").data["token"]
    assert api(cindy).post("/api/attendance/scan", {"token": tok3}, format="json").status_code == 403


def test_staff_qr_expires_after_30_seconds(wendy, monkeypatch):
    from workforce import services as S
    t0 = 1_900_000_000
    monkeypatch.setattr(S.time, "time", lambda: t0)
    tok = S.staff_qr_token(wendy.staff_profile)
    monkeypatch.setattr(S.time, "time", lambda: t0 + 31)
    sid, why = S.staff_qr_check(tok)
    assert sid is None and "expired" in why
    monkeypatch.setattr(S.time, "time", lambda: t0 + 10)
    assert S.staff_qr_check(tok)[0] == wendy.staff_profile.pk
    assert S.staff_qr_check(tok[:-1] + ("0" if tok[-1] != "0" else "1"))[0] is None       # tampered


def test_cannot_scan_own_code(api, manager):
    from workforce import services as S
    tok = S.staff_qr_token(manager.staff_profile)
    assert api(manager).post("/api/attendance/scan", {"token": tok}, format="json").data["code"] == "own_code"
