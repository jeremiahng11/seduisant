"""Web Push for the client app (and any browser that opts in).

Works on Android (Chrome, Samsung Internet, Firefox), on iPhone / iPad from iOS 16.4 when the app is added to the
Home Screen, and on desktop browsers. No Apple / Google developer accounts needed: messages are encrypted and signed
with our VAPID key.

Keys: VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY (environment) if set; otherwise generated once and kept in the database.
VAPID_SUBJECT: contact address push services can reach (mailto:…).
"""
import base64
import json
import logging
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.db import IntegrityError
from django.utils import timezone

log = logging.getLogger(__name__)
MAX_FAILURES = 5


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def keys():
    """(public key for the browser, private key PEM for signing)."""
    pub, priv = os.environ.get("VAPID_PUBLIC_KEY", ""), os.environ.get("VAPID_PRIVATE_KEY", "")
    if pub and priv:
        return pub, priv.replace("\\n", "\n")
    from core.models import SystemSetting
    row = SystemSetting.objects.filter(key="VAPID_KEYS").first()
    if row:
        return row.value["public"], row.value["private"]
    k = ec.generate_private_key(ec.SECP256R1())
    priv_pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                               serialization.NoEncryption()).decode()
    pub_raw = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    try:
        SystemSetting.objects.create(key="VAPID_KEYS", value={"public": _b64(pub_raw), "private": priv_pem})
    except IntegrityError:          # another worker made them first
        pass
    row = SystemSetting.objects.get(key="VAPID_KEYS")
    return row.value["public"], row.value["private"]


def subject():
    return os.environ.get("VAPID_SUBJECT", "mailto:it@seduisant.com.my")


def send(sub, payload):
    """True if delivered. Removes subscriptions the push service says are gone."""
    from pywebpush import WebPushException, webpush
    from py_vapid import Vapid
    _, priv = keys()
    try:
        webpush(subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=json.dumps(payload), vapid_private_key=Vapid.from_pem(priv.encode()),
                vapid_claims={"sub": subject()}, ttl=24 * 3600, timeout=10)
    except WebPushException as e:
        code = getattr(e.response, "status_code", None)
        if code in (404, 410):          # unsubscribed / expired
            sub.delete()
            return False
        sub.failures += 1
        if sub.failures >= MAX_FAILURES:
            sub.delete()
        else:
            sub.save(update_fields=["failures"])
        log.warning("push failed (%s) for user %s", code, sub.user_id)
        return False
    except Exception as e:  # network trouble: try again next time
        log.warning("push error for user %s: %s", sub.user_id, e)
        return False
    sub.failures, sub.last_ok_at = 0, timezone.now()
    sub.save(update_fields=["failures", "last_ok_at"])
    return True


def send_to_user(user, title, body="", url="", tag="", notification_id=None):
    n = 0
    for sub in list(user.push_subscriptions.all()):
        n += send(sub, {"title": title, "body": body, "url": url or "/", "tag": tag, "id": notification_id})
    return n
