"""Each staff member's usual working hours (Mon–Sun), set one by one or from a CSV template, and used to fill
the duty roster. The roster day is what counts for clock-in and lateness, so filling it puts her own hours there."""
import csv
import io
import re
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Q

from core import audit
from core.errors import BusinessError

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
TIME_RE = re.compile(r"^(\d{1,2})[:.]?(\d{2})\s*-\s*(\d{1,2})[:.]?(\d{2})$")


def parse(cell):
    """'10:00-19:00' -> ('10:00', '19:00'); 'OFF' -> 'OFF'; '' -> None. Raises ValueError for anything else."""
    v = (cell or "").strip()
    if not v:
        return None
    if v.upper() == "OFF":
        return "OFF"
    m = TIME_RE.match(v)
    if not m:
        raise ValueError(f"'{v}' isn't understood: use 10:00-19:00, OFF, or leave it empty")
    try:
        a = datetime.strptime(f"{m.group(1)}:{m.group(2)}", "%H:%M").time()
        b = datetime.strptime(f"{m.group(3)}:{m.group(4)}", "%H:%M").time()
    except ValueError:
        raise ValueError(f"'{v}' isn't a real time")
    if b <= a:
        raise ValueError(f"'{v}': the clock-out time must be after the clock-in time")
    return (f"{a:%H:%M}", f"{b:%H:%M}")


def clean(hours):
    """Validate a {day: cell} dict into the stored form {day: '10:00-19:00' | 'OFF'} (days left empty are dropped)."""
    out = {}
    for d in DAYS:
        p = parse((hours or {}).get(d, ""))
        if p is not None:
            out[d] = "OFF" if p == "OFF" else f"{p[0]}-{p[1]}"
    return out


def staff_for(outlet):
    from people.models import StaffProfile
    return list(StaffProfile.objects.filter(Q(user__outlet=outlet) | Q(other_outlets=outlet), user__is_active=True)
                .select_related("user").distinct().order_by("user__name"))


def rows(outlet):
    return [{"id": sp.pk, "name": sp.user.name, "code": sp.user.staff_code or "", "position": sp.position,
             "main_outlet": sp.user.outlet_id == outlet.pk, "hours": sp.work_hours or {}} for sp in staff_for(outlet)]


def save(outlet, items, by):
    """items: [{id, hours: {mon: '10:00-19:00', ...}}]. Only staff of this outlet. Audited per person."""
    from people.models import StaffProfile
    allowed = {sp.pk for sp in staff_for(outlet)}
    changed = 0
    with transaction.atomic():
        for it in items or []:
            sp = StaffProfile.objects.select_related("user").filter(pk=it.get("id")).first()
            if sp is None or sp.pk not in allowed:
                raise BusinessError("not_found", "That staff member isn't at this outlet", 404)
            try:
                new = clean(it.get("hours"))
            except ValueError as e:
                raise BusinessError("bad_hours", f"{sp.user.name}: {e}")
            if new != (sp.work_hours or {}):
                before = sp.work_hours or {}
                sp.work_hours = new
                sp.save(update_fields=["work_hours"])
                audit.log("staff.work_hours", actor=by, outlet=outlet, entity="StaffProfile", entity_id=sp.pk,
                          before={"name": sp.user.name, "hours": before}, after={"hours": new})
                refill_staff(sp, by)
                changed += 1
    return changed


def template(outlet):
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow([f"# Working hours for {outlet.name} ({outlet.code}). For each day type the clock-in and clock-out "
                "time like 10:00-19:00, or OFF for her usual day off; leave a day empty if it varies. Don't change "
                "the first two columns. Upload it on the Duty Roster page (Working hours)."])
    w.writerow(["Staff code", "Staff name"] + DAY_NAMES)
    for sp in staff_for(outlet):
        h = sp.work_hours or {}
        w.writerow([sp.user.staff_code or "", sp.user.name] + [h.get(d, "") for d in DAYS])
    return buf.getvalue()


def upload(raw, outlet, by, dry=True):
    from people.models import StaffProfile
    text = raw.decode("utf-8-sig", errors="replace")
    data = [r for r in csv.reader(io.StringIO(text)) if r and any(c.strip() for c in r)]
    data = [r for r in data if not r[0].lstrip().startswith("#")]
    if not data or data[0][0].strip().lower() != "staff code" or len(data[0]) < 9:
        raise BusinessError("bad_file", "This isn't the working-hours template. Download a fresh one (Working hours → "
                                        "Download template).")
    allowed = {sp.pk: sp for sp in staff_for(outlet)}
    by_code = {sp.user.staff_code: sp for sp in allowed.values() if sp.user.staff_code}
    by_name = {sp.user.name.strip().lower(): sp for sp in allowed.values()}
    report = {"changed": 0, "unchanged": 0, "problems": [], "dry_run": dry, "preview": []}
    items = []
    for n, r in enumerate(data[1:], start=3):
        code, name = r[0].strip(), (r[1].strip() if len(r) > 1 else "")
        sp = by_code.get(code) or by_name.get(name.lower())
        if sp is None:
            other = StaffProfile.objects.filter(user__staff_code=code).exists() if code else False
            report["problems"].append(f"Row {n}: {'that staff member is at another outlet' if other else 'no staff member'} "
                                      f"with code '{code}' or name '{name}' here")
            continue
        try:
            new = clean({d: (r[i + 2] if i + 2 < len(r) else "") for i, d in enumerate(DAYS)})
        except ValueError as e:
            report["problems"].append(f"Row {n} ({sp.user.name}): {e}")
            continue
        if new == (sp.work_hours or {}):
            report["unchanged"] += 1
            continue
        report["changed"] += 1
        report["preview"].append({"name": sp.user.name, "hours": new})
        items.append({"id": sp.pk, "hours": new})
    if not dry and items:
        save(outlet, items, by)
        audit.log("staff.work_hours_import", actor=by, outlet=outlet, entity="StaffProfile",
                  after={"changed": len(items)})
    return report


def _weeks():
    from core import conf
    try:
        return max(0, min(int(conf.get("ROSTER_AUTO_WEEKS") or 0), 8))
    except (TypeError, ValueError):
        return 0


def refill_staff(sp, by):
    """Her usual hours changed: days that were filled in automatically (and not changed by hand) follow the new hours."""
    from people.models import Shift
    weeks = _weeks()
    if not weeks or not sp.user.outlet_id:
        return
    today = date.today()
    Shift.objects.filter(staff=sp, date__gt=today, auto=True, kind__in=[Shift.Kind.WORK, Shift.Kind.OFF]).delete()
    fill_roster(sp.user.outlet, today + timedelta(days=1), today + timedelta(days=weeks * 7), by, only=sp)


def repeat_week(outlet, monday, by):
    """The week being viewed becomes each person's usual week (her own shifts that week, Mon–Sun). Days she's on
    leave or has nothing planned keep her previous usual hours."""
    from people.models import Shift
    monday = monday - timedelta(days=monday.weekday())
    items, names = [], []
    for sp in staff_for(outlet):
        if sp.user.outlet_id != outlet.pk:
            continue
        hours = dict(sp.work_hours or {})
        got = False
        for sh in Shift.objects.filter(staff=sp, date__gte=monday, date__lte=monday + timedelta(days=6)):
            d = DAYS[sh.date.weekday()]
            if sh.kind == Shift.Kind.OFF:
                hours[d], got = "OFF", True
            elif sh.kind in (Shift.Kind.WORK, Shift.Kind.STAND_IN) and sh.start and sh.end:
                hours[d], got = f"{sh.start:%H:%M}-{sh.end:%H:%M}", True
        if got:
            items.append({"id": sp.pk, "hours": hours})
            names.append(sp.user.name)
    changed = save(outlet, items, by) if items else 0
    weeks = _weeks()
    made = fill_roster(outlet, date.today() + timedelta(days=1), date.today() + timedelta(days=weeks * 7), by)["created"] \
        if weeks else 0
    audit.log("roster.repeat_week", actor=by, outlet=outlet, entity="Shift",
              after={"week_of": monday, "staff": names, "changed": changed, "added": made})
    return {"staff": len(items), "changed": changed, "weeks": weeks}


def auto_fill_all():
    """Nightly: keep every outlet's roster filled ROSTER_AUTO_WEEKS ahead from each person's usual hours."""
    from core.models import Outlet
    weeks = _weeks()
    if not weeks:
        return 0
    today = date.today()
    n = 0
    for o in Outlet.objects.filter(is_active=True):
        n += fill_roster(o, today, today + timedelta(days=weeks * 7), None)["created"]
    return n


def fill_roster(outlet, start, end, by, only=None):
    """Put each staff member's usual hours on the roster for these days, where nothing is planned yet (shifts and
    leave already there are kept). Only at her main outlet."""
    from people.api import ShiftSerializer
    from people.models import Shift
    if not 0 <= (end - start).days <= 62:
        raise BusinessError("bad_range", "Choose up to two months at a time.")
    made, skipped, no_hours = 0, 0, []
    with transaction.atomic():
        for sp in staff_for(outlet):
            if sp.user.outlet_id != outlet.pk or (only is not None and sp.pk != only.pk):
                continue
            h = sp.work_hours or {}
            if not h:
                no_hours.append(sp.user.name)
                continue
            have = set(Shift.objects.filter(staff=sp, date__gte=start, date__lte=end).values_list("date", flat=True))
            d = start
            stop = min(end, sp.last_day) if sp.last_day else end      # nothing after her last working day
            while d <= stop:
                cell = h.get(DAYS[d.weekday()])
                if cell and d not in have:
                    if cell == "OFF":
                        kw = dict(kind=Shift.Kind.OFF, start=None, end=None)
                    else:
                        a, b = parse(cell)
                        kw = dict(kind=Shift.Kind.WORK, start=datetime.strptime(a, "%H:%M").time(),
                                  end=datetime.strptime(b, "%H:%M").time())
                    sh = Shift.objects.create(staff=sp, outlet=outlet, date=d, published=True, auto=True, **kw)
                    if by is not None:        # the nightly job logs one summary line instead
                        audit.log("roster.set", actor=by, outlet=outlet, entity="Shift", entity_id=sh.pk,
                                  after=ShiftSerializer(sh).data | {"via": "working hours"})
                    made += 1
                elif cell:
                    skipped += 1
                d += timedelta(days=1)
        if made or by is not None:
            audit.log("roster.fill_from_hours", actor=by, outlet=outlet, entity="Shift",
                      after={"from": start, "to": end, "created": made, "kept": skipped})
    from bookings.services import bump_availability
    transaction.on_commit(bump_availability)
    return {"created": made, "kept": skipped, "no_hours": no_hours}
