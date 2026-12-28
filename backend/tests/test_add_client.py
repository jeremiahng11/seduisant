"""Staff add new clients in the console."""


def test_front_desk_adds_client_with_app_password(api, frontdesk, jb):
    r = api(frontdesk).post("/api/clients", {"name": "Mei Ling", "phone": "012-777 8899", "gender": "Female",
                                             "date_of_birth": "1992-03-04", "source": "Instagram",
                                             "marketing_consent": True, "app_password": True}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["phone"] == "+60127778899" and r.data["home_outlet"] == jb.pk and len(r.data["temporary_password"]) == 8
    from people.models import Client
    c = Client.objects.get(pk=r.data["id"])
    assert c.user.role == "CLIENT" and c.user.must_change_password and c.user.check_password(r.data["temporary_password"])
    from core.models import AuditLog
    log = AuditLog.objects.get(action="client.create")
    assert r.data["temporary_password"] not in str(log.after)
    # she can now sign in to the app
    ok = api().post("/api/auth/member/login", {"phone": "0127778899", "password": r.data["temporary_password"]}, format="json")
    assert ok.status_code == 200


def test_duplicate_number_points_to_existing_client(api, frontdesk, tess):
    r = api(frontdesk).post("/api/clients", {"name": "Someone", "phone": tess.phone}, format="json")
    assert r.status_code == 409 and tess.client.code in r.data["detail"]


def test_staff_number_refused_and_rules(api, owner, frontdesk, cindy, manager, jb):
    assert api(frontdesk).post("/api/clients", {"name": "Xin Yi", "phone": cindy.phone}, format="json").status_code == 409
    assert api(cindy).post("/api/clients", {"name": "Ann Tan", "phone": "0129990001"}, format="json").status_code == 403
    assert api(frontdesk).post("/api/clients", {"name": "A", "phone": "0129990001"}, format="json").status_code == 400
    assert api(frontdesk).post("/api/clients", {"name": "Ann Tan", "phone": "12"}, format="json").status_code == 400
    r = api(owner).post("/api/clients", {"name": "Ann Tan", "phone": "0129990001", "home_outlet": jb.pk}, format="json")
    assert r.status_code == 201 and r.data["temporary_password"] == ""
