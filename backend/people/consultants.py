"""Matching the consultant names from the previous system (e.g. "JANICE EG") to staff in this one."""
import re

from django.db.models import Q


def _norm(s):
    return [t for t in re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper()).split() if t]


class Matcher:
    def __init__(self):
        from core.models import Outlet
        from people.models import StaffProfile
        self.outlets = {o.code.upper() for o in Outlet.objects.all()}
        self.staff = [(sp, _norm(sp.user.name), (sp.user.staff_code or "").upper(), getattr(sp.user.outlet, "code", "").upper())
                      for sp in StaffProfile.objects.filter(user__is_active=True).select_related("user", "user__outlet")]
        self._cache = {}

    def match(self, name, prefer_outlet=""):
        """The one staff member the old name points at, or None when it isn't clear."""
        key = (name or "").strip().upper(), (prefer_outlet or "").upper()
        if key in self._cache:
            return self._cache[key]
        toks = _norm(name)
        hit = None
        if toks:
            hint = prefer_outlet.upper() if prefer_outlet else ""
            if len(toks) > 1 and toks[-1] in self.outlets:          # "JANICE EG" → Janice at outlet EG
                hint, toks = toks[-1], toks[:-1]
            exact = [s for s in self.staff if s[1] == toks or s[2] == " ".join(toks)]
            loose = exact or [s for s in self.staff if s[1] and s[1][0] == toks[0] and all(t in s[1] for t in toks)]
            if len(loose) > 1 and hint:
                loose = [s for s in loose if s[3] == hint] or loose
            hit = loose[0][0] if len(loose) == 1 else None
        self._cache[key] = hit
        return hit


def unlinked_names(base=None):
    from people.models import Client
    from django.db.models import Count
    return list((base if base is not None else Client.objects.all()).filter(consultant__isnull=True).exclude(legacy_consultant="")
                .values("legacy_consultant").annotate(n=Count("id")).order_by("legacy_consultant"))


def link(name, staff, by, base=None):
    from core import audit
    from people.models import Client
    qs = (base if base is not None else Client.objects.all()).filter(Q(legacy_consultant__iexact=name.strip()), consultant__isnull=True)
    n = qs.update(consultant=staff)
    audit.log("clients.link_consultant", actor=by, entity="StaffProfile", entity_id=staff.pk,
              after={"old_name": name, "staff": staff.user.name, "clients": n})
    return n
