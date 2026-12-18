"""Authenticator-app (TOTP) MFA for staff: Google/Microsoft Authenticator, 1Password, Authy...

Flow on the staff console:
  phone -> password + 6-digit code from the app            (enrolled staff)
  phone -> password (+ SMS code if SMS works) -> scan QR -> code   (first sign-in, or after HQ resets it)
"""
import time

import pyotp
from django.conf import settings
from django.core import signing

from core.crypto import decrypt, encrypt

ISSUER = "Séduisant"
SETUP_SALT = "mfa-setup"
SETUP_MAX_AGE = 600  # 10 minutes to scan and confirm


def required_for(user):
    return user.is_internal and settings.SEDUISANT["STAFF_MFA"] == "required"


def sms_available():
    return bool(settings.SEDUISANT["SMS_PROVIDER"]) or bool(settings.SEDUISANT["OTP_DEV_ECHO"])


def start_setup(user):
    """Create a new pending secret (not active until confirmed) and a short-lived setup token."""
    secret = pyotp.random_base32()
    user.mfa_secret = encrypt(secret)
    user.save(update_fields=["mfa_secret"])
    uri = pyotp.TOTP(secret).provisioning_uri(name=f"{user.name} ({user.phone})", issuer_name=ISSUER)
    token = signing.dumps({"u": user.pk}, salt=SETUP_SALT)
    return {"mfa_setup_required": True, "setup_token": token, "otpauth": uri, "secret": secret}


def user_from_setup_token(token):
    from core.models import User
    try:
        data = signing.loads(token, salt=SETUP_SALT, max_age=SETUP_MAX_AGE)
    except signing.BadSignature:
        return None
    return User.objects.filter(pk=data.get("u"), is_active=True).first()


def verify(user, code):
    """Check a 6-digit code against the user's secret, allowing ±30 s clock drift, never the same code twice."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != 6 or not user.mfa_secret:
        return False
    totp = pyotp.TOTP(decrypt(user.mfa_secret))
    now = int(time.time())
    for drift in (0, -1, 1):
        step = now // 30 + drift
        if totp.at(step * 30) == code:
            from core.models import User
            # atomic replay guard: only succeeds if this time-step hasn't been used yet
            return User.objects.filter(pk=user.pk, mfa_last_step__lt=step).update(mfa_last_step=step) == 1
    return False
