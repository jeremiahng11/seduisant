"""Biometric sign-in for the client app: WebAuthn passkeys (Face ID, Touch ID, fingerprint, Windows Hello).

The phone keeps the private key and only releases a signature after the client's face / fingerprint; the server keeps
the public key. Passwords keep working; a passkey is an extra, faster way in. Staff are not offered this (they use
password + authenticator).
Relying party = the client app's host (CLIENT_APP_URL), overridable with PASSKEY_RP_ID / PASSKEY_ORIGINS.
"""
import json
import os
import secrets
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                      verify_authentication_response, verify_registration_response)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                      ResidentKeyRequirement, UserVerificationRequirement)

from core import audit
from core.api import OtpThrottle, _tokens
from core.errors import BusinessError
from core.models import Passkey, Role

TTL = 300
MAX_PER_USER = 5


def _rp():
    app = settings.SEDUISANT.get("CLIENT_APP_URL", "")
    rp_id = os.environ.get("PASSKEY_RP_ID") or urlparse(app).hostname or "localhost"
    origins = [o.strip().rstrip("/") for o in os.environ.get("PASSKEY_ORIGINS", "").split(",") if o.strip()]
    if not origins:
        origins = [app.rstrip("/")]
    return rp_id, origins


def _client_only(user):
    if user.role != Role.CLIENT:
        raise BusinessError("clients_only", "Face ID / fingerprint sign-in is for the client app", 403)


@api_view(["POST"])
def register_options(request):
    u = request.user
    _client_only(u)
    if u.passkeys.count() >= MAX_PER_USER:
        raise BusinessError("too_many_passkeys", "You already have 5 devices set up. Remove one first.")
    rp_id, _ = _rp()
    opts = generate_registration_options(
        rp_id=rp_id, rp_name="Séduisant", user_id=f"seduisant-{u.pk}".encode(), user_name=u.phone,
        user_display_name=u.name or u.phone,
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(p.credential_id)) for p in u.passkeys.all()],
        authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                                                               user_verification=UserVerificationRequirement.REQUIRED),
        timeout=120000)
    cache.set(f"pk:reg:{u.pk}", opts.challenge, TTL)
    return Response({"options": json.loads(options_to_json(opts))})


@api_view(["POST"])
def register_verify(request):
    u = request.user
    _client_only(u)
    challenge = cache.get(f"pk:reg:{u.pk}")
    if not challenge:
        raise BusinessError("passkey_expired", "That took too long. Please try again.")
    rp_id, origins = _rp()
    cred = request.data.get("credential") or {}
    try:
        v = verify_registration_response(credential=cred, expected_challenge=challenge, expected_rp_id=rp_id,
                                         expected_origin=origins, require_user_verification=True)
    except (InvalidRegistrationResponse, ValueError, KeyError, TypeError) as e:
        raise BusinessError("passkey_invalid", f"Couldn't set up Face ID / fingerprint ({e}).")
    cache.delete(f"pk:reg:{u.pk}")
    cid = bytes_to_base64url(v.credential_id)
    if Passkey.objects.filter(credential_id=cid).exists():
        raise BusinessError("passkey_exists", "This device is already set up.")
    pk = Passkey.objects.create(user=u, credential_id=cid, public_key=v.credential_public_key, sign_count=v.sign_count,
                                transports=(cred.get("response") or {}).get("transports") or [],
                                name=(request.data.get("name") or "This phone")[:60])
    audit.log("auth.passkey_added", actor=u, entity="Passkey", entity_id=pk.pk, after={"name": pk.name})
    return Response({"id": pk.pk, "name": pk.name, "created_at": pk.created_at})


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def login_options(request):
    rp_id, _ = _rp()
    opts = generate_authentication_options(rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED,
                                           timeout=120000)
    flow = secrets.token_urlsafe(18)
    cache.set(f"pk:auth:{flow}", opts.challenge, TTL)
    return Response({"flow": flow, "options": json.loads(options_to_json(opts))})


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([OtpThrottle])
def login_verify(request):
    flow = str(request.data.get("flow") or "")
    challenge = cache.get(f"pk:auth:{flow}")
    if not challenge:
        raise BusinessError("passkey_expired", "That took too long. Please try again.")
    cache.delete(f"pk:auth:{flow}")
    cred = request.data.get("credential") or {}
    pk = Passkey.objects.select_related("user").filter(credential_id=str(cred.get("id") or "")).first()
    if not pk:
        raise BusinessError("passkey_unknown", "This Face ID / fingerprint isn't set up for any account. Sign in with "
                                               "your password, then turn it on under Me.", 401)
    rp_id, origins = _rp()
    try:
        v = verify_authentication_response(credential=cred, expected_challenge=challenge, expected_rp_id=rp_id,
                                           expected_origin=origins, credential_public_key=bytes(pk.public_key),
                                           credential_current_sign_count=pk.sign_count, require_user_verification=True)
    except (InvalidAuthenticationResponse, ValueError, KeyError, TypeError):
        audit.log("auth.passkey_failed", actor=pk.user, entity="Passkey", entity_id=pk.pk)
        raise BusinessError("passkey_invalid", "Face ID / fingerprint sign-in didn't work. Use your password.", 401)
    user = pk.user
    if not user.is_active or user.role != Role.CLIENT:
        raise BusinessError("inactive", "This account can't sign in", 403)
    if user.locked_until and user.locked_until > timezone.now():
        raise BusinessError("locked", "Too many wrong attempts. Try again later.", 429)
    pk.sign_count, pk.last_used_at = v.new_sign_count, timezone.now()
    pk.save(update_fields=["sign_count", "last_used_at"])
    return _tokens(user)


@api_view(["GET"])
def my_passkeys(request):
    return Response([{"id": p.pk, "name": p.name, "created_at": p.created_at, "last_used_at": p.last_used_at}
                     for p in request.user.passkeys.all()])


@api_view(["DELETE"])
def remove_passkey(request, pk):
    p = request.user.passkeys.filter(pk=pk).first()
    if not p:
        raise BusinessError("not_found", "Not found", 404)
    audit.log("auth.passkey_removed", actor=request.user, entity="Passkey", entity_id=p.pk, after={"name": p.name})
    p.delete()
    return Response(status=204)
