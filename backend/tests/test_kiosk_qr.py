"""The clock-in QR changes every minute and only that minute's code works."""
import pytest

from workforce import services

pytestmark = pytest.mark.django_db


def test_qr_valid_for_the_current_minute_only(monkeypatch, jb):
    t = 1_800_000_000 - (1_800_000_000 % 60) + 30          # 30 s into a minute
    monkeypatch.setattr(services.time, "time", lambda: t)
    tok = services.kiosk_token(jb.pk)
    assert services.kiosk_token_valid(jb.pk, tok)
    monkeypatch.setattr(services.time, "time", lambda: t + 32)          # 2 s into the next minute: grace
    assert services.kiosk_token_valid(jb.pk, tok)
    monkeypatch.setattr(services.time, "time", lambda: t + 40)          # 10 s into the next minute: expired
    assert not services.kiosk_token_valid(jb.pk, tok)
    assert services.kiosk_token(jb.pk) != tok
