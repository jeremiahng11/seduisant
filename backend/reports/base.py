"""Report framework: a registry of reports, the filters they share, and permissions.

Every report is a function taking a Ctx and returning a Table. Filters: date range, region, outlet, staff, and
'by outlet' (one row per outlet) vs consolidated. People without group reports see their own outlet only.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from core.errors import BusinessError
from core.models import Outlet

SALES = ("reports.outlet", "reports.group")
HQ = ("reports.group",)
STOCK = ("stock.manage", "reports.outlet", "reports.group")
HR = ("attendance.all", "attendance.outlet", "hr.approve_all", "hr.approve_outlet", "reports.group")
PAY = ("payroll.view",)
AUDIT = ("audit.all", "audit.outlet")

REGISTRY = {}
GROUPS = ["Sales", "Accounting & payments", "Customers", "Appointments & treatments", "Staff & payroll", "Inventory",
          "HQ management"]


@dataclass
class Col:
    key: str
    label: str
    type: str = "text"          # text | money | int | num | pct | date | datetime
    total: bool = None          # money columns total by default

    def as_dict(self):
        return {"key": self.key, "label": self.label, "type": self.type}

    @property
    def sums(self):
        return self.total if self.total is not None else self.type == "money"


@dataclass
class Table:
    columns: list
    rows: list
    notes: list = field(default_factory=list)
    total_row: bool = True

    def totals(self):
        if not self.total_row or not self.rows:
            return None
        out = {}
        for c in self.columns:
            if c.sums:
                out[c.key] = sum((Decimal(str(r.get(c.key) or 0)) for r in self.rows), Decimal("0"))
        return out or None


@dataclass
class Report:
    key: str
    group: str
    title: str
    fn: object
    caps: tuple = SALES
    all_caps: tuple = ("reports.group",)
    filters: str = "dros"      # d=dates r=region o=outlet s=staff b=by-outlet c=client search n=days
    desc: str = ""

    def allowed(self, u):
        return any(u.has_cap(c) for c in self.caps)


def report(key, group, title, caps=SALES, filters="dro", desc="", all_caps=("reports.group",)):
    def wrap(fn):
        REGISTRY[key] = Report(key, group, title, fn, caps, all_caps, filters, desc)
        return fn
    return wrap


class Ctx:
    def __init__(self, user, rep, params):
        self.user, self.rep, p = user, rep, params
        today = timezone.localdate()
        try:
            self.d_from = date.fromisoformat(p.get("from")) if p.get("from") else today.replace(day=1)
            self.d_to = date.fromisoformat(p.get("to")) if p.get("to") else today
        except ValueError:
            raise BusinessError("bad_date", "Dates must look like 2026-12-31")
        if self.d_to < self.d_from:
            raise BusinessError("bad_date", "The end date is before the start date")
        if (self.d_to - self.d_from).days > 3700:
            raise BusinessError("bad_date", "Choose a range of up to 10 years")
        tz = timezone.get_current_timezone()
        self.start = timezone.make_aware(datetime.combine(self.d_from, time.min), tz)
        self.end = timezone.make_aware(datetime.combine(self.d_to + timedelta(days=1), time.min), tz)
        self.by_outlet = str(p.get("by_outlet", "")).lower() in ("1", "true", "yes")
        self.q = (p.get("q") or "").strip()
        try:
            self.days = max(int(p.get("days") or 90), 1)
        except ValueError:
            self.days = 90
        self.region = (p.get("region") or "").upper()
        self.staff = int(p["staff"]) if str(p.get("staff") or "").isdigit() else None
        # outlets this person may see, narrowed by the filters
        all_ok = any(user.has_cap(c) for c in rep.all_caps)
        if not all_ok:
            if not user.outlet_id:
                raise BusinessError("no_outlet", "You're not attached to an outlet, so there's nothing to report", 403)
            ids = [user.outlet_id]
        else:
            ids = None
        if p.get("outlet"):
            want = [int(x) for x in str(p["outlet"]).split(",") if x.strip().isdigit()]
            ids = want if ids is None else [i for i in ids if i in want]
        if self.region:
            reg = list(Outlet.objects.filter(region=self.region).values_list("pk", flat=True))
            ids = reg if ids is None else [i for i in ids if i in reg]
        self.outlet_ids = ids
        self.all_outlets = all_ok

    def oq(self, field="outlet"):
        """Q limiting a queryset to the chosen outlets."""
        return Q() if self.outlet_ids is None else Q(**{f"{field}__in": self.outlet_ids})

    def outlets(self):
        qs = Outlet.objects.all().order_by("name")
        return qs if self.outlet_ids is None else qs.filter(pk__in=self.outlet_ids)

    def describe(self):
        parts = [f"{self.d_from:%d %b %Y} – {self.d_to:%d %b %Y}"] if "d" in self.rep.filters else []
        if self.region:
            parts.append(f"Region {self.region}")
        if self.outlet_ids is not None:
            names = list(Outlet.objects.filter(pk__in=self.outlet_ids).values_list("name", flat=True))
            parts.append("Outlet: " + (", ".join(names) if len(names) <= 4 else f"{len(names)} outlets"))
        else:
            parts.append("All outlets")
        if self.staff:
            from people.models import StaffProfile
            sp = StaffProfile.objects.select_related("user").filter(pk=self.staff).first()
            if sp:
                parts.append(f"Staff: {sp.user.name}")
        if self.by_outlet:
            parts.append("by outlet")
        if self.q:
            parts.append(f"Search: {self.q}")
        return " · ".join(parts)


def months(d_from, d_to):
    y, m = d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def money(v):
    return Decimal(str(v or 0)).quantize(Decimal("0.01"))


def pct(a, b):
    return (Decimal(str(a)) * 100 / Decimal(str(b))).quantize(Decimal("0.1")) if b else None


def local(dt):
    return timezone.localtime(dt) if dt else None


def run(user, key, params, limit=5000):
    rep = REGISTRY.get(key)
    if rep is None:
        raise BusinessError("not_found", "No such report", 404)
    if not rep.allowed(user):
        raise BusinessError("forbidden", "You don't have access to this report", 403)
    ctx = Ctx(user, rep, params)
    t = rep.fn(ctx)
    rows = t.rows
    return rep, ctx, t, rows[:limit], len(rows) > limit
