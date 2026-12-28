"""Face ID / fingerprint sign-in for clients, with a software authenticator standing in for the phone."""
import hashlib
import json
import os

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

ORIGIN = "https://app.example"


def b64(b):
    return bytes_to_base64url(b)


class Phone:
    def __init__(self, rp_id="app.example"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.rp_hash = hashlib.sha256(rp_id.encode()).digest()
        self.count = 0

    def _client_data(self, kind, challenge, origin=ORIGIN):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False}).encode()

    def create(self, options, origin=ORIGIN):
        nums = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        auth = self.rp_hash + bytes([0x45]) + (0).to_bytes(4, "big") + bytes(16) + len(self.cred_id).to_bytes(2, "big") + self.cred_id + cose
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth})
        cd = self._client_data("webauthn.create", options["challenge"], origin)
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(cd), "attestationObject": b64(att), "transports": ["internal"]}}

    def get(self, options, origin=ORIGIN, uv=True):
        self.count += 1
        auth = self.rp_hash + bytes([0x05 if uv else 0x01]) + self.count.to_bytes(4, "big")
        cd = self._client_data("webauthn.get", options["challenge"], origin)
        sig = self.key.sign(auth + hashlib.sha256(cd).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(cd), "authenticatorData": b64(auth), "signature": b64(sig),
                             "userHandle": None}}


@pytest.fixture
def rp(settings):
    settings.SEDUISANT = {**settings.SEDUISANT, "CLIENT_APP_URL": ORIGIN}


def _register(api, user, phone):
    o = api(user).post("/api/auth/passkey/register/options").data["options"]
    assert o["rp"]["id"] == "app.example" and o["authenticatorSelection"]["userVerification"] == "required"
    return api(user).post("/api/auth/passkey/register/verify", {"credential": phone.create(o), "name": "iPhone"}, format="json")


def test_client_turns_on_face_id_and_signs_in_with_it(api, rp, tess):
    phone = Phone()
    r = _register(api, tess, phone)
    assert r.status_code == 200 and r.data["name"] == "iPhone"
    assert api(tess).get("/api/me/passkeys").data[0]["name"] == "iPhone"
    lo = api().post("/api/auth/passkey/login/options").data
    r = api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": phone.get(lo["options"])}, format="json")
    assert r.status_code == 200 and r.data["user"]["id"] == tess.pk and r.data["access"]
    # the same challenge can't be used twice
    again = api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": phone.get(lo["options"])}, format="json")
    assert again.status_code == 400
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="auth.passkey_added").exists()


def test_wrong_site_or_no_fingerprint_is_refused(api, rp, tess):
    phone = Phone()
    _register(api, tess, phone)
    lo = api().post("/api/auth/passkey/login/options").data
    bad = api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": phone.get(lo["options"], origin="https://evil.example")}, format="json")
    assert bad.status_code == 401
    lo = api().post("/api/auth/passkey/login/options").data
    nouv = api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": phone.get(lo["options"], uv=False)}, format="json")
    assert nouv.status_code == 401
    stranger = Phone()
    lo = api().post("/api/auth/passkey/login/options").data
    assert api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": stranger.get(lo["options"])}, format="json").status_code == 401


def test_removed_device_and_staff_rules(api, rp, tess, cindy):
    phone = Phone()
    pid = _register(api, tess, phone).data["id"]
    assert api(tess).delete(f"/api/me/passkeys/{pid}").status_code == 204
    lo = api().post("/api/auth/passkey/login/options").data
    assert api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": phone.get(lo["options"])}, format="json").status_code == 401
    assert api(cindy).post("/api/auth/passkey/register/options").status_code == 403
    tess.is_active = False; tess.save()
    p2 = Phone()
    # a disabled account can't sign in even with a valid passkey
    from core.models import Passkey
    tess.is_active = True; tess.save()
    _register(api, tess, p2)
    tess.is_active = False; tess.save()
    lo = api().post("/api/auth/passkey/login/options").data
    assert api().post("/api/auth/passkey/login/verify", {"flow": lo["flow"], "credential": p2.get(lo["options"])}, format="json").status_code == 403
    assert Passkey.objects.filter(user=tess).count() == 1
