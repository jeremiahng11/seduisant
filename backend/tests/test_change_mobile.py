"""Changing the mobile number someone signs in with, keeping the numbers they used before."""
import pytest

from core.models import AuditLog, Notification, Role, User
from people.models import Client
from tests.conftest import user

pytestmark = pytest.mark.django_db


def test_hq_changes_staff_number_and_old_one_is_kept(api, hq, cindy):
    old = cindy.phone
    r = api(hq).patch(f"/api/users/{cindy.pk}", {"phone": "012-999 8888"}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["phone"] == "+60129998888"
    assert r.data["previous_phones"][0]["phone"] == old and r.data["previous_phones"][0]["changed_by"] == hq.name
    cindy = user("+60129998888")
    assert not User.objects.filter(phone=old).exists()
    log = AuditLog.objects.get(action="user.phone_change")
    assert log.before == {"phone": old} and log.after["phone"] == "+60129998888"
    assert Notification.objects.filter(user=cindy, kind="account").exists()
    # changing it again keeps both earlier numbers, newest first
    api(hq).patch(f"/api/users/{cindy.pk}", {"phone": "012-777 6666"}, format="json")
    assert [p["phone"] for p in api(hq).get(f"/api/users/{cindy.pk}").data["previous_phones"]] == ["+60129998888", old]


def test_number_already_used(api, owner, hq, cindy, wendy):
    r = api(hq).patch(f"/api/users/{cindy.pk}", {"phone": wendy.phone}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "phone_taken"
    assert api(hq).post("/api/users", {"name": "Dup", "phone": wendy.phone, "role": "STAFF"},
                        format="json").status_code == 400
    assert api(hq).patch(f"/api/users/{owner.pk}", {"phone": "012-111 2222"}, format="json").status_code == 403


def test_staff_takes_number_a_client_signed_up_with(api, hq, cindy):
    cu = User.objects.create_user("+60135550000", name="Some Client", role=Role.CLIENT)
    cl = Client.objects.create(user=cu, code="SC001")
    assert api(hq).patch(f"/api/users/{cindy.pk}", {"phone": "013-555 0000"}, format="json").status_code == 200
    cl.refresh_from_db(), cu.refresh_from_db()
    assert cu.phone.startswith("~") and cl.contact_phone == "+60135550000"


def test_front_desk_changes_client_number_old_one_still_findable(api, frontdesk):
    cu = User.objects.create_user("+60136660000", "Secret1234", name="Mei Ling", role=Role.CLIENT)
    cl = Client.objects.create(user=cu, code="ML001", home_outlet_id=frontdesk.outlet_id)
    r = api(frontdesk).post(f"/api/clients/{cl.pk}/change-phone", {"phone": "013-777 0000"}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["phone"] == "+60137770000" and r.data["previous_phones"][0]["phone"] == "+60136660000"
    found = api(frontdesk).get("/api/clients?q=0136660000").data["results"]
    assert [c["id"] for c in found] == [cl.pk]
    # she signs in with the new number and the same password
    ok = api().post("/api/auth/member/login", {"phone": "013-777 0000", "password": "Secret1234"}, format="json")
    assert ok.status_code == 200
    # another client's number can't be taken
    other = User.objects.create_user("+60138880000", name="Other", role=Role.CLIENT)
    Client.objects.create(user=other, code="OT001")
    r = api(frontdesk).post(f"/api/clients/{cl.pk}/change-phone", {"phone": "013-888 0000"}, format="json")
    assert r.status_code == 400 and "OT001" in r.json()["detail"]


def test_new_staff_with_a_number_a_client_uses(api, hq, jb, cindy):
    cu = User.objects.create_user("+60164512369", name="Ah Mei", role=Role.CLIENT)
    cl = Client.objects.create(user=cu, code="AM001")
    r = api(hq).post("/api/users", {"name": "Ah Mei", "phone": "016-451 2369", "role": "STAFF", "outlet": jb.pk}, format="json")
    assert r.status_code == 201, r.data
    assert "keeps it as her contact number" in r.data["phone_note"]
    cu.refresh_from_db(); cl.refresh_from_db()
    assert cu.phone.startswith("~") and cl.contact_phone == "+60164512369"
    # another staff member's number: refused, saying whose it is
    r = api(hq).post("/api/users", {"name": "Copy", "phone": cindy.phone, "role": "STAFF", "outlet": jb.pk}, format="json")
    assert r.status_code == 400 and cindy.name in str(r.data)
