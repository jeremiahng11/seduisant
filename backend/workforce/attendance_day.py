"""A staff member's day: first clock-in, last clock-out, the shift she should have worked, and whether she came in
late or left early — unless approved leave / MC covers it or her manager excused it with a remark."""
from datetime import datetime, time, timedelta

from django.utils import timezone

from core import conf


def _t(v, fallback):
    try:
        h, m = str(v).split(":")[:2]
        return time(int(h), int(m))
    except Exception:
        return fallback


def fmt_mins(m):
    """380 → "6h 20m", 45 → "45 min"."""
    m = int(m or 0)
    if m < 60:
        return f"{m} min"
    h, r = divmod(m, 60)
    return f"{h}h {r}m" if r else f"{h}h"


def rules():
    return {"selfie_required": str(conf.get("CLOCK_SELFIE_REQUIRED")).lower() in ("1", "true"),
            "late_grace": int(conf.get("ATTENDANCE_LATE_GRACE_MIN")), "early_grace": int(conf.get("ATTENDANCE_EARLY_GRACE_MIN")),
            "default_start": str(conf.get("ATTENDANCE_DEFAULT_START")), "default_end": str(conf.get("ATTENDANCE_DEFAULT_END"))}


def days(staff_ids, d_from, d_to):
    """{(staff_id, date): {...}} for every day someone clocked, was rostered, or has a remark."""
    from people.models import Shift
    from workforce.models import AttendanceRemark, ClockEvent, LeaveRequest
    r = rules()
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(d_from, time(0)), tz)
    end = timezone.make_aware(datetime.combine(d_to + timedelta(days=1), time(0)), tz)
    out = {}

    def row(sid, day):
        return out.setdefault((sid, day), {"staff": sid, "date": day, "events": [], "shift": None, "remark": None, "leave": None})

    evq = ClockEvent.objects.filter(at__gte=start, at__lt=end, result__in=["ACCEPTED", "CORRECTED"]).order_by("at")
    shq = Shift.objects.filter(date__gte=d_from, date__lte=d_to).select_related("leave_request__leave_type")
    rmq = AttendanceRemark.objects.filter(date__gte=d_from, date__lte=d_to).select_related("by")
    lvq = LeaveRequest.objects.filter(status="APPROVED", starts__lte=d_to, ends__gte=d_from).select_related("leave_type")
    if staff_ids is not None:
        evq, shq, rmq, lvq = (q.filter(staff_id__in=staff_ids) for q in (evq, shq, rmq, lvq))
    for e in evq:
        row(e.staff_id, timezone.localtime(e.at).date())["events"].append(e)
    for s in shq:
        row(s.staff_id, s.date)["shift"] = s
    for m in rmq:
        row(m.staff_id, m.date)["remark"] = m
    for lr in lvq:
        day = max(lr.starts, d_from)
        while day <= min(lr.ends, d_to):
            if (lr.staff_id, day) in out:
                out[(lr.staff_id, day)]["leave"] = lr
            day += timedelta(days=1)
    for (sid, day), d in out.items():
        evs = d["events"]
        ins = [e.at for e in evs if e.kind == "IN"]
        outs = [e.at for e in evs if e.kind == "OUT"]
        first, last = (min(ins) if ins else None), (max(outs) if outs else None)
        s = d["shift"]
        working = s is None or s.kind in ("WORK", "STAND_IN")
        if s is not None and s.kind == "LEAVE" and getattr(s, "half", ""):
            working = True
        p_start = s.start if s is not None and s.start else _t(r["default_start"], time(10))
        p_end = s.end if s is not None and s.end else _t(r["default_end"], time(19))
        lr, m = d["leave"], d["remark"]
        half = (lr.half if lr is not None else "") or (getattr(s, "half", "") if s is not None else "")
        if half == "AM":
            p_start = max(p_start, time(13))
        elif half == "PM":
            p_end = min(p_end, time(13))
        late = early = 0
        if working and first:
            planned = timezone.make_aware(datetime.combine(day, p_start), tz)
            mins = int((first - planned).total_seconds() // 60)
            late = mins if mins > r["late_grace"] else 0
        if working and last and (not ins or last >= max(ins)):        # she's clocked out for the day
            planned = timezone.make_aware(datetime.combine(day, p_end), tz)
            mins = int((planned - last).total_seconds() // 60)
            early = mins if mins > r["early_grace"] else 0
        full_leave = lr is not None and not (lr.half_day or lr.half)
        late_ok = bool(late) and (full_leave or half == "AM" or (m is not None and m.excuse_late))
        early_ok = bool(early) and (full_leave or half == "PM" or (m is not None and m.excuse_early))
        worked, since = 0.0, None             # time actually clocked in: each in → out (breaks and gaps left out)
        for e in evs:
            if e.kind in ("IN", "BREAK_END"):
                since = since or e.at
            elif e.kind in ("OUT", "BREAK_START") and since:
                worked += (e.at - since).total_seconds()
                since = None
        d.update(worked_h=round(worked / 3600, 2) if worked else None, first_in=first, last_out=last, planned_start=p_start, planned_end=p_end, late_min=late, early_min=early,
                 worked_off=s is not None and s.kind == "OFF" and bool(first),     # came in on her day off
                 late_excused=late_ok, early_excused=early_ok, clocked_in_now=bool(ins) and (not outs or max(ins) > max(outs)),
                 leave_name=(lr.leave_type.name + (" (half day)" if (lr.half_day or lr.half) else "")) if lr else "")
    return out


def as_json(d, name="", outlet=""):
    m = d["remark"]
    fmt = lambda v: timezone.localtime(v).strftime("%H:%M") if v else None  # noqa: E731
    flags = []
    if d["late_min"]:
        flags.append("Late" + (" (excused)" if d["late_excused"] else ""))
    if d["early_min"]:
        flags.append("Left early" + (" (excused)" if d["early_excused"] else ""))
    if d.get("worked_off"):
        flags.append("Worked on day off")
    label = {"IN": "in", "OUT": "out", "BREAK_START": "break", "BREAK_END": "back"}
    return {"clocks": [{"kind": e.kind, "label": label.get(e.kind, e.kind), "at": fmt(e.at)} for e in d["events"]],
            "hours": d.get("worked_h"),
            "staff": d["staff"], "name": name, "outlet": outlet, "date": d["date"].isoformat(),
            "first_in": fmt(d["first_in"]), "last_out": fmt(d["last_out"]), "clocked_in_now": d["clocked_in_now"],
            "planned": f"{d['planned_start']:%H:%M}–{d['planned_end']:%H:%M}",
            "rostered": d["shift"] is not None and d["shift"].kind in ("WORK", "STAND_IN"),
            "worked_off": bool(d.get("worked_off")), "late_min": d["late_min"], "early_min": d["early_min"], "late_excused": d["late_excused"],
            "early_excused": d["early_excused"], "leave": d["leave_name"], "flags": flags,
            "remark": {"text": m.remark, "excuse_late": m.excuse_late, "excuse_early": m.excuse_early,
                       "by": m.by.name if m.by else "", "at": m.at} if m else None}
