"""Access control: what each role can do, user groups, and 'what can this person do, and why'.

Everyone with users.manage (Owner, HQ Admin) can use it, with two limits:
  * payroll / salary features can only be handed out by the Owner (to a role, a group or a person);
  * only the Owner can change what HQ Admins can do (so nobody can raise their own access).
Every change is in the audit trail.
"""
from rest_framework import serializers, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core import audit
from core.errors import BusinessError
from core.models import AccessGroup, Role, RoleSetting, User
from core.permissions import (ACCOUNTS_FORBIDDEN, AREAS, CAPS, OWNER_ONLY_GRANT, ROLE_CAPS, HasCap, caps_for,
                              explain, reset_role_cache, role_caps)

EDITABLE_ROLES = [Role.HQ_ADMIN, Role.HR_ADMIN, Role.OUTLET_MANAGER, Role.FRONT_DESK, Role.STAFF, Role.ACCOUNTS]


def _check_caps(by, caps, what):
    unknown = set(caps) - set(CAPS)
    if unknown:
        raise BusinessError("unknown_feature", "Unknown feature: " + ", ".join(sorted(unknown)))
    if set(caps) & OWNER_ONLY_GRANT and by.role != Role.OWNER:
        raise BusinessError("owner_only", f"Only the Owner can give salary / payroll access ({what}).", 403)


def _roles(by):
    out = []
    for role in [Role.OWNER] + EDITABLE_ROLES:
        rs = RoleSetting.objects.filter(role=role).first()
        out.append({"role": role, "label": Role(role).label, "defaults": sorted(ROLE_CAPS.get(role, set())),
                    "added": sorted(rs.added) if rs else [], "removed": sorted(rs.removed) if rs else [],
                    "caps": sorted(role_caps(role)),
                    "users": User.objects.filter(role=role, is_active=True).count(),
                    "editable": role != Role.OWNER and (role != Role.HQ_ADMIN or by.role == Role.OWNER)})
    return out


@api_view(["GET"])
@permission_classes([HasCap.of("users.manage")])
def features(request):
    """Every feature (grouped by area), every role with its features, and the user groups."""
    return Response({
        "areas": [{"area": area, "features": [{"cap": c, "label": CAPS[c], "owner_only": c in OWNER_ONLY_GRANT,
                                                "never_accounts": c in ACCOUNTS_FORBIDDEN} for c in keys]}
                  for area, keys in AREAS],
        "roles": _roles(request.user),
        "groups": GroupSerializer(AccessGroup.objects.prefetch_related("members"), many=True).data,
        "is_owner": request.user.role == Role.OWNER})


@api_view(["PUT"])
@permission_classes([HasCap.of("users.manage")])
def set_role(request, role):
    """{caps: [...]}: the features this role should have. Stored as changes from the built-in defaults."""
    if role not in EDITABLE_ROLES:
        raise BusinessError("not_editable", "This role can't be changed (the Owner always has everything).")
    if role == Role.HQ_ADMIN and request.user.role != Role.OWNER:
        raise BusinessError("owner_only", "Only the Owner can change what HQ Admins can do.", 403)
    want = set(request.data.get("caps") or [])
    defaults = set(ROLE_CAPS[role])
    added, removed = want - defaults, defaults - want
    before = role_caps(role)
    unknown = want - set(CAPS)
    if unknown:
        raise BusinessError("unknown_feature", "Unknown feature: " + ", ".join(sorted(unknown)))
    _check_caps(request.user, want - before, Role(role).label)       # newly switched on
    if role == Role.ACCOUNTS and want & ACCOUNTS_FORBIDDEN:
        raise BusinessError("never_accounts", "Accounts can never have salary or payroll access.")
    RoleSetting.objects.update_or_create(role=role, defaults={"added": sorted(added), "removed": sorted(removed),
                                                              "updated_by": request.user})
    reset_role_cache()
    after = role_caps(role)
    audit.log("access.role_change", entity="Role", entity_id=role,
              before={"features": sorted(before)},
              after={"switched_on": sorted(after - before), "switched_off": sorted(before - after),
                     "people_affected": User.objects.filter(role=role, is_active=True).count()})
    return Response(_roles(request.user))


class GroupSerializer(serializers.ModelSerializer):
    members = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=User.objects.exclude(role__in=[Role.CLIENT, Role.OWNER]))
    member_names = serializers.SerializerMethodField()

    class Meta:
        model = AccessGroup
        fields = ["id", "name", "description", "caps", "members", "member_names", "updated_at"]

    def get_member_names(self, g):
        return [{"id": u.pk, "name": u.name, "role": u.role, "outlet": getattr(u.outlet, "code", "")}
                for u in g.members.all().select_related("outlet")]

    def validate(self, data):
        by = self.context["request"].user
        caps = set(data.get("caps", getattr(self.instance, "caps", None) or []))
        old = set(getattr(self.instance, "caps", None) or [])
        _check_caps(by, caps - old, "user group")
        # a group that carries salary access: only the Owner may change it or who is in it
        if (caps | old) & OWNER_ONLY_GRANT and by.role != Role.OWNER:
            raise BusinessError("owner_only", "This group includes salary / payroll access: only the Owner can "
                                              "change it.", 403)
        if not (data.get("name") or getattr(self.instance, "name", "")).strip():
            raise BusinessError("name_required", "Give the group a name.")
        return data


def _snap(g):
    return {"name": g.name, "features": sorted(g.caps or []),
            "members": sorted(f"{u.staff_code or u.pk} {u.name}" for u in g.members.all())}


class GroupViewSet(viewsets.ModelViewSet):
    serializer_class = GroupSerializer
    permission_classes = [HasCap.of("users.manage")]
    queryset = AccessGroup.objects.prefetch_related("members")
    pagination_class = None

    def perform_create(self, ser):
        g = ser.save()
        audit.log("access.group_create", entity="AccessGroup", entity_id=g.pk, after=_snap(g))

    def perform_update(self, ser):
        before = _snap(ser.instance)
        g = ser.save()
        after = _snap(g)
        audit.log("access.group_change", entity="AccessGroup", entity_id=g.pk, before=before, after=after)

    def perform_destroy(self, g):
        if set(g.caps or []) & OWNER_ONLY_GRANT and self.request.user.role != Role.OWNER:
            raise BusinessError("owner_only", "Only the Owner can delete a group with salary access.", 403)
        before = _snap(g)
        g.delete()
        audit.log("access.group_delete", entity="AccessGroup", entity_id=before["name"][:40], before=before)


@api_view(["GET"])
@permission_classes([HasCap.of("users.manage")])
def check_user(request, user_id):
    """What this person can do, feature by feature, and why."""
    u = User.objects.select_related("outlet").filter(pk=user_id).exclude(role=Role.CLIENT).first()
    if u is None:
        raise BusinessError("not_found", "No such staff member.", 404)
    return Response({"id": u.pk, "name": u.name, "role": u.role, "role_label": u.get_role_display(),
                     "outlet": getattr(u.outlet, "code", ""), "active": u.is_active,
                     "groups": list(u.access_groups.values_list("name", flat=True)),
                     "features": explain(u)})


@api_view(["GET"])
@permission_classes([HasCap.of("users.manage")])
def who_has(request):
    """Everyone who has one feature: ?cap=payroll.view"""
    cap = request.query_params.get("cap", "")
    if cap not in CAPS:
        raise BusinessError("unknown_feature", "Choose a feature.")
    people = []
    for u in User.objects.filter(is_active=True).exclude(role=Role.CLIENT).select_related("outlet", "staff_profile") \
            .order_by("name"):
        if cap in caps_for(u):
            people.append({"id": u.pk, "name": u.name, "role": u.role, "outlet": getattr(u.outlet, "code", "")})
    return Response({"cap": cap, "label": CAPS[cap], "people": people})
