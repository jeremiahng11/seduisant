"""Web push: subscribe a phone, notifications reach it, gone phones are dropped, private text stays off the lock screen."""
import pytest


class Resp:
    def __init__(self, code):
        self.status_code = code


@pytest.fixture
def pushed(monkeypatch):
    sent = []
    import pywebpush

    def fake(subscription_info, data, vapid_private_key, vapid_claims, ttl, timeout):
        if "gone" in subscription_info["endpoint"]:
            raise pywebpush.WebPushException("gone", response=Resp(410))
        sent.append((subscription_info["endpoint"], data, vapid_claims))
    monkeypatch.setattr(pywebpush, "webpush", fake)
    return sent


SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "BPk" + "A" * 84, "auth": "x" * 22}}


def test_key_is_stable_and_public(api, db):
    k1 = api().get("/api/push/key").data["public_key"]
    assert len(k1) > 80 and api().get("/api/push/key").data["public_key"] == k1


def test_client_gets_her_notifications_on_the_phone(api, tess, frontdesk, pushed, django_capture_on_commit_callbacks):
    assert api(tess).post("/api/me/push/subscribe", {"subscription": SUB, "device": "iPhone"}, format="json").status_code == 200
    from core.notify import notify
    with django_capture_on_commit_callbacks(execute=True):
        notify(tess, "booking_confirmed", "You're confirmed!", "Facial · Fri 10:00", appointment=42)
    import json
    ep, data, claims = pushed[-1]
    d = json.loads(data)
    assert ep == SUB["endpoint"] and d["title"] == "You're confirmed!" and d["url"] == "/bookings/42"
    assert claims["sub"].startswith("mailto:")
    with django_capture_on_commit_callbacks(execute=True):
        notify(tess, "security", "Your authenticator was reset", "secret details")
    assert "secret" not in pushed[-1][1]
    assert api(tess).post("/api/me/push/test").data["sent"] == 1


def test_gone_phones_are_removed_and_bad_input_refused(api, tess, pushed, django_capture_on_commit_callbacks):
    from core.models import PushSubscription
    api(tess).post("/api/me/push/subscribe", {"subscription": {**SUB, "endpoint": "https://push.example/gone"}}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        from core.notify import notify
        notify(tess, "invoice", "New invoice", "RM 100")
    assert not PushSubscription.objects.filter(endpoint__contains="gone").exists()
    assert api(tess).post("/api/me/push/subscribe", {"subscription": {"endpoint": "http://x"}}, format="json").status_code == 400
    api(tess).post("/api/me/push/subscribe", {"subscription": SUB}, format="json")
    assert api(tess).post("/api/me/push/unsubscribe", {"endpoint": SUB["endpoint"]}, format="json").data["removed"] == 1
