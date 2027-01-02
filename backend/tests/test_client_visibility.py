"""Which clients staff see: own / outlet / all / none, per company or per person; assigning consultants."""
from django.core.cache import cache


def ids(r):
    d = r.data
    return {c["id"] for c in (d["results"] if isinstance(d, dict) else d)}


def other_client(jb):
    from core.models import Role, User
    from people.models import Client
    u = User.objects.create_user("+60127770001", name="Other Outlet Client", role=Role.CLIENT)
    return Client.objects.create(user=u, code="CZZ001", home_outlet=jb)


def set_default(api, owner, v):
    r = api(owner).put("/api/access/client-visibility", {"default": v}, format="json")
    assert r.status_code == 200 and r.data["default"] == v
    cache.clear()


def test_default_is_own_clients_only(api, cindy, jb):
    c = other_client(jb)
    assert c.pk not in ids(api(cindy).get("/api/clients?limit=500"))
    assert api(cindy).get("/api/me").data["client_access"] == "OWN"


def test_company_setting_outlet_all_none(api, owner, cindy, jb, tess):
    c = other_client(jb)
    set_default(api, owner, "OUTLET")
    assert c.pk in ids(api(cindy).get("/api/clients?limit=500"))
    set_default(api, owner, "ALL")
    assert c.pk in ids(api(cindy).get("/api/clients?limit=500"))
    set_default(api, owner, "NONE")
    assert ids(api(cindy).get("/api/clients?limit=500")) == set()
    assert api(cindy).get(f"/api/clients/{tess.client.pk}").status_code == 404
    # still findable on an invoice by exact mobile number
    assert tess.client.pk in ids(api(cindy).get("/api/clients", {"q": tess.phone}))
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="access.client_visibility").count() == 3


def test_per_person_override_and_tagging(api, owner, manager, cindy, jb):
    c = other_client(jb)
    r = api(owner).put("/api/access/client-visibility", {"staff_id": cindy.staff_profile.pk, "access": "ALL"}, format="json")
    me = next(p for p in r.data["people"] if p["user_id"] == cindy.pk)
    assert me["override"] == "ALL" and me["effective"] == "ALL"
    from core.models import User
    fresh = lambda: User.objects.get(pk=cindy.pk)          # each real request loads the user afresh
    assert c.pk in ids(api(fresh()).get("/api/clients?limit=500"))
    api(owner).put("/api/access/client-visibility", {"staff_id": cindy.staff_profile.pk, "access": ""}, format="json")
    assert c.pk not in ids(api(fresh()).get("/api/clients?limit=500"))
    # manager makes Cindy the consultant → she sees the client as hers
    r = api(manager).post("/api/clients/assign", {"client_ids": [c.pk], "staff_id": cindy.staff_profile.pk}, format="json")
    assert r.status_code == 200 and r.data["changed"] == 1
    mine = api(cindy).get("/api/clients?relationship=assigned&limit=500").data
    rows = mine["results"] if isinstance(mine, dict) else mine
    row = next(x for x in rows if x["id"] == c.pk)
    assert row["relationship"] == "assigned" and row["consultant"]
    api(owner).post("/api/clients/assign", {"client_ids": [c.pk], "remove": True}, format="json")
    c.refresh_from_db()
    assert c.consultant_id is None
    assert c.pk not in ids(api(fresh()).get("/api/clients?limit=500"))
    assert api(cindy).post("/api/clients/assign", {"client_ids": [c.pk], "staff_id": cindy.staff_profile.pk}, format="json").status_code == 403
    assert api(cindy).get("/api/access/client-visibility").status_code == 403


def test_front_desk_and_hq_unaffected(api, owner, frontdesk, jb):
    c = other_client(jb)
    set_default(api, owner, "NONE")
    assert c.pk in ids(api(frontdesk).get("/api/clients?limit=500"))
    assert c.pk in ids(api(owner).get("/api/clients?limit=500"))


def test_staff_find_clients_of_other_outlets_by_search(api, frontdesk, cindy, jb):
    """Clients visit other outlets: searching finds her group-wide and her profile opens; browsing stays scoped."""
    from core.models import Outlet, Role, User
    from people.models import Client
    other = Outlet.objects.exclude(pk=jb.pk).first()
    u = User.objects.create_user("+60127770099", name="Wandering Client", role=Role.CLIENT)
    c = Client.objects.create(user=u, code="CZZ099", home_outlet=other)
    for who in (frontdesk, cindy):
        assert c.pk not in ids(api(who).get("/api/clients?limit=500"))
        assert c.pk in ids(api(who).get("/api/clients", {"q": "Wandering"}))
        assert c.pk in ids(api(who).get("/api/clients", {"q": "70099"}))
        assert api(who).get(f"/api/clients/{c.pk}").status_code == 200
        assert c.pk not in ids(api(who).get("/api/clients", {"q": "Wa"}))          # too short to search the group
