"""Members (clients) sign in with mobile number + password. No SMS codes."""
import pytest


@pytest.fixture
def member(db, frontdesk):
    from core.models import Role, User
    from people.models import Client
    u = User.objects.create_user("+60125550111", name="Ann Member", role=Role.CLIENT)   # imported: no password yet
    return Client.objects.create(user=u, code="ZM001", home_outlet_id=frontdesk.outlet_id)


def test_front_desk_sets_password_then_member_signs_in(api, member, frontdesk, settings):
    c = api()
    r = c.post("/api/auth/member/login", {"phone": "012-555 0111", "password": "whatever1"}, format="json")
    assert r.status_code == 401 and r.json()["code"] == "no_password"
    t = api(frontdesk).post(f"/api/clients/{member.id}/set-password", {}, format="json")
    assert t.status_code == 200
    temp = t.data["temporary_password"]
    r = c.post("/api/auth/member/login", {"phone": "0125550111", "password": temp}, format="json")
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is True
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['access']}")
    assert c.post("/api/auth/password", {"new_password": "1111111"}, format="json").status_code == 400   # too short
    assert c.post("/api/auth/password", {"new_password": "Glow2027ann"}, format="json").status_code == 200
    c.credentials()
    r = c.post("/api/auth/member/login", {"phone": "+60125550111", "password": "Glow2027ann"}, format="json")
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is False


def test_lockout_after_wrong_passwords(api, member, frontdesk, settings):
    from django.core.cache import cache
    temp = api(frontdesk).post(f"/api/clients/{member.id}/set-password", {}, format="json").data["temporary_password"]
    for i in range(5):
        cache.clear()   # step past the per-IP rate limit to reach the per-account lock
        assert api().post("/api/auth/member/login", {"phone": "+60125550111", "password": f"nope{i}xyz"},
                          format="json").status_code == 401
    cache.clear()
    r = api().post("/api/auth/member/login", {"phone": "+60125550111", "password": temp}, format="json")
    assert r.status_code == 429 and r.json()["code"] == "locked"
    api(frontdesk).post(f"/api/clients/{member.id}/set-password", {}, format="json")   # reset unlocks
    member.user.refresh_from_db()
    assert member.user.locked_until is None


def test_register_new_member_but_not_existing_number(api, member):
    c = api()
    r = c.post("/api/auth/member/register", {"phone": "+60125550111", "name": "Imposter", "password": "Takeover99"}, format="json")
    assert r.status_code == 409                                       # can't claim an existing member's number
    r = c.post("/api/auth/member/register", {"phone": "+60125550999", "name": "New Lady", "password": "Fresh2027x"}, format="json")
    assert r.status_code == 200 and r.json()["user"]["role"] == "CLIENT"
    r = c.post("/api/auth/member/login", {"phone": "+60125550999", "password": "Fresh2027x"}, format="json")
    assert r.status_code == 200


def test_staff_number_cannot_use_member_login(api, owner):
    r = api().post("/api/auth/member/login", {"phone": owner.phone, "password": "x" * 10}, format="json")
    assert r.status_code == 403


def test_client_cannot_reset_others(api, member, frontdesk):
    from core.models import Role, User
    from people.models import Client
    other = Client.objects.create(user=User.objects.create_user("+60125550222", "Other2027xx", name="Other", role=Role.CLIENT), code="ZM002")
    c = api(other.user)
    assert c.post(f"/api/clients/{member.id}/set-password", {}, format="json").status_code == 403
