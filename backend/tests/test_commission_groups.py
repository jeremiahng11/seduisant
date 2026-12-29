def test_hq_creates_group_adds_members_and_rate(api, hq, cindy, cindy2=None):
    from people.models import StaffProfile
    r = api(hq).post("/api/commission-groups", {"name": "Senior beauticians"}, format="json")
    assert r.status_code == 201
    gid = r.data["id"]
    m = api(hq).post(f"/api/commission-groups/{gid}/members", {"staff_ids": [cindy.staff_profile.pk]}, format="json")
    assert m.status_code == 200 and m.data["members"] == [{"id": cindy.staff_profile.pk, "name": cindy.name}]
    assert StaffProfile.objects.get(pk=cindy.staff_profile.pk).commission_group_id == gid
    rule = api(hq).post("/api/commission/rules", {"scope": "GROUP", "group": gid, "item_type": "ANY", "rate_percent": "6"}, format="json")
    assert rule.status_code == 201
    # can't delete a group that still has rates; remove rate, then group
    assert api(hq).delete(f"/api/commission-groups/{gid}").status_code == 400
    assert api(hq).delete(f"/api/commission/rules/{rule.data['id']}").status_code == 204
    assert api(hq).delete(f"/api/commission-groups/{gid}").status_code == 204
    assert StaffProfile.objects.get(pk=cindy.staff_profile.pk).commission_group_id is None
    from core.models import AuditLog
    assert AuditLog.objects.filter(action__startswith="commission.group").count() >= 3


def test_staff_cannot_manage_groups(api, cindy):
    assert api(cindy).post("/api/commission-groups", {"name": "X"}, format="json").status_code == 403
