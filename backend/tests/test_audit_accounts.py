"""Every account change is in the audit trail: new users, password changes and resets, role changes, sign-ups."""
from core.models import AuditLog


def _has(action, **after):
    qs = AuditLog.objects.filter(action=action)
    for k, v in after.items():
        qs = qs.filter(**{f"after__{k}": v})
    return qs.exists()


def test_admin_creates_user_and_changes_password(db, api, hq):
    from core.models import User
    c = api(hq)
    r = c.post("/api/users", {"phone": "0125550444", "name": "New Front Desk", "role": "FRONT_DESK",
                              "outlet": hq.outlet_id or 1, "password": "Start2027xyz"}, format="json")
    assert r.status_code == 201, r.data
    uid = r.data["id"]
    assert _has("user.create", name="New Front Desk", password_set=True)
    c.patch(f"/api/users/{uid}", {"password": "Another2027x", "role": "STAFF"}, format="json")
    e = AuditLog.objects.filter(action="user.update", entity_id=str(uid)).latest("id")
    assert e.after["password_changed"] is True and e.before["role"] == "FRONT_DESK" and e.after["role"] == "STAFF"
    assert AuditLog.objects.filter(action="auth.password_reset_by_admin", entity_id=str(uid)).exists()
    # the password itself is never stored in the log
    assert "Another2027x" not in str(list(AuditLog.objects.values_list("after", flat=True)))
    assert User.objects.get(pk=uid).check_password("Another2027x")


def test_member_signup_and_password_change_logged(db, api):
    c = api()
    r = c.post("/api/auth/member/register", {"phone": "+60125550555", "name": "Signup Lady", "password": "Fresh2027x"}, format="json")
    assert r.status_code == 200
    assert AuditLog.objects.filter(action="member.register").exists()
    assert AuditLog.objects.filter(action="auth.register.ok").exists()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['access']}")
    c.post("/api/auth/password", {"old_password": "Fresh2027x", "new_password": "Newer2027xy"}, format="json")
    assert AuditLog.objects.filter(action="auth.password_change").exists()
    assert AuditLog.objects.filter(action="auth.password_change.ok").exists()
    assert "Newer2027xy" not in str(list(AuditLog.objects.values_list("after", flat=True)))
