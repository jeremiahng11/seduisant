from datetime import date
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from bookings.models import Appointment
from core import audit
from core.errors import BusinessError
from core.middleware import client_ip
from core.models import Outlet
from core.permissions import HasCap, IsInternal
from people.models import StaffProfile
from workforce import services
from workforce.models import (AttendanceCorrection, ClockEvent, Device, ExtraHoursClaim, ExtraHoursPermission,
                              LeaveEntitlement, LeaveRequest, LeaveType, TimeCreditEntry, TimeOffUse)


def _scope(qs, user, all_cap, outlet_cap, staff_field="staff"):
    if user.has_cap(all_cap):
        return qs
    if user.has_cap(outlet_cap):
        return qs.filter(**{f"{staff_field}__user__outlet_id": user.outlet_id})
    return qs.filter(**{f"{staff_field}__user": user})


# ---------------- Attendance ----------------
@api_view(["GET"])
@permission_classes([HasCap.of("bookings.outlet", "bookings.all")])
def kiosk(request):
    """Front-desk tablet: the live, rotating clock-in QR for this outlet."""
    u = request.user
    outlet_id = (request.query_params.get("outlet") if u.has_cap("bookings.all") else None) or u.outlet_id
    if not outlet_id:
        raise BusinessError("outlet_required", "Choose which outlet this kiosk is at")
    outlet = Outlet.objects.filter(pk=outlet_id, is_active=True).first()
    if outlet is None:
        raise BusinessError("outlet_required", "Choose which outlet this kiosk is at")
    outlet_id = outlet.pk
    from core import conf
    win = int(conf.get("KIOSK_QR_WINDOW_SECONDS"))
    now = timezone.now().timestamp()
    return Response({"outlet": outlet_id, "outlet_name": outlet.name, "token": services.kiosk_token(outlet_id), "refresh_in": int(win - now % win),
                     "server_time": timezone.now()})


@api_view(["GET"])
@permission_classes([IsInternal])
def my_qr(request):
    """The staff member's own clock-in QR (changes every 30 s). Only on her registered, approved phone."""
    from workforce.models import Device
    sp = getattr(request.user, "staff_profile", None)
    if sp is None:
        raise BusinessError("not_staff", "Only staff have a clock-in code")
    dev = Device.objects.filter(user=request.user, device_hash=services.device_hash(request.headers.get("X-Device-Id") or "")).first()
    if not (dev and dev.approved):
        if not dev and request.headers.get("X-Device-Id"):
            Device.objects.get_or_create(user=request.user, device_hash=services.device_hash(request.headers["X-Device-Id"]),
                                         defaults={"label": "New phone"})
        raise BusinessError("device_not_approved", "Your clock-in code only shows on your registered phone. "
                                                   "Ask your manager to approve this phone (Attendance → Phones waiting).", 403)
    from core import conf
    return Response({"token": services.staff_qr_token(sp), "valid_for": int(conf.get("STAFF_QR_SECONDS")),
                     "next": services.next_kind(sp), "name": request.user.name, "server_time": timezone.now()})


@api_view(["POST"])
@permission_classes([HasCap.of("attendance.outlet", "attendance.all")])
def scan(request):
    """Outlet manager / front desk scans a staff member's QR to clock her in or out. {token, kind?, outlet?}"""
    u = request.user
    outlet_id = request.data.get("outlet") if u.has_cap("attendance.all") else None
    outlet = Outlet.objects.filter(pk=outlet_id or u.outlet_id).first()
    if outlet is None:
        raise BusinessError("outlet_required", "Choose the outlet you're scanning at")
    ev = services.clock_by_scan(u, outlet, request.data.get("token"), request.data.get("kind") or None, ip=client_ip(request))
    from workforce import attendance_day as A
    day = timezone.localtime(ev.at).date()
    d = A.days([ev.staff_id], day, day).get((ev.staff_id, day))
    note = ""
    if d and ev.kind == "IN" and d["late_min"] and ev.at == d["first_in"]:
        note = f"{A.fmt_mins(d['late_min'])} late (shift {d['planned_start']:%H:%M})" + (" — excused" if d["late_excused"] else "")
    elif d and ev.kind == "OUT" and d["early_min"]:
        note = f"Leaving {A.fmt_mins(d['early_min'])} early (shift ends {d['planned_end']:%H:%M})" + (" — excused" if d["early_excused"] else "")
    return Response({"result": ev.result, "at": ev.at, "kind": ev.kind, "staff": ev.staff.user.name,
                     "outlet": outlet.name, "note": note}, status=201)


@api_view(["GET"])
@permission_classes([IsInternal])
def my_attendance(request):
    """A staff member's own clocks: now (in / out since when), today's clocks and her last ?days= days (default 14)."""
    from datetime import timedelta
    from workforce import attendance_day as A
    sp = getattr(request.user, "staff_profile", None)
    if sp is None:
        raise BusinessError("not_staff", "Only staff clock in")
    try:
        n = max(1, min(int(request.query_params.get("days") or 14), 62))
    except ValueError:
        n = 14
    today = timezone.localdate()
    dd = A.days([sp.pk], today - timedelta(days=n - 1), today)
    t = dd.get((sp.pk, today))
    evs = [{"kind": e.kind, "at": e.at, "outlet": e.outlet.name, "result": e.result}
           for e in ClockEvent.objects.filter(staff=sp, at__date=today).select_related("outlet").order_by("at")]
    last = next((e for e in reversed(evs) if e["result"] in ("ACCEPTED", "CORRECTED")), None)
    history = [A.as_json(d) for (sid, day), d in sorted(dd.items(), key=lambda kv: kv[0][1], reverse=True)
               if d["events"] or d["leave"] or (d["shift"] is not None and day < today)]
    return Response({"rules": A.rules(), "in_now": bool(last and last["kind"] in ("IN", "BREAK_END", "BREAK_START")),
                     "on_break": bool(last and last["kind"] == "BREAK_START"), "last": last, "today": evs,
                     "next": services.next_kind(sp), "today_summary": A.as_json(t) if t else None, "history": history})


@api_view(["GET"])
@permission_classes([IsInternal])
def whos_in(request):
    """Who's clocked in right now at an outlet — every staff member sees her own outlet; HQ any (?outlet=)."""
    from people.models import Shift, StaffProfile
    from workforce import attendance_day as A
    u = request.user
    today = timezone.localdate()
    outlet_id = request.query_params.get("outlet") if (u.has_cap("attendance.all") or u.has_cap("bookings.all")) else u.outlet_id
    staff = StaffProfile.objects.filter(user__is_active=True).select_related("user", "user__outlet")
    if outlet_id:
        rostered = Shift.objects.filter(date=today, outlet_id=outlet_id).values("staff_id")
        staff = staff.filter(Q(user__outlet_id=outlet_id) | Q(pk__in=rostered))
    elif not (u.has_cap("attendance.all") or u.has_cap("bookings.all")):
        raise BusinessError("no_outlet", "You're not attached to an outlet", 403)
    staff = list(staff.order_by("user__name"))
    dd = A.days([s.pk for s in staff], today, today)
    rows = []
    for s in staff:
        d = dd.get((s.pk, today))
        evs = [e for e in (d["events"] if d else [])]
        last = evs[-1] if evs else None
        state = "NOT_IN" if last is None else {"IN": "IN", "BREAK_END": "IN", "BREAK_START": "BREAK", "OUT": "OUT"}[last.kind]
        sh = d["shift"] if d else None
        rows.append({"staff": s.pk, "name": s.user.name, "outlet": getattr(s.user.outlet, "name", ""), "position": s.position,
                     "state": state, "since": last.at if last else None, "first_in": d["first_in"] if d else None,
                     "shift": (f"{sh.start:%H:%M}–{sh.end:%H:%M}" if sh is not None and sh.start and sh.end else
                               (sh.get_kind_display() if sh is not None else "")),
                     "leave": d["leave_name"] if d else "", "late_min": d["late_min"] if d else 0})
    order = {"IN": 0, "BREAK": 1, "OUT": 2, "NOT_IN": 3}
    rows.sort(key=lambda r: (order[r["state"]], r["name"]))
    return Response({"date": today.isoformat(), "in": sum(1 for r in rows if r["state"] in ("IN", "BREAK")), "rows": rows})


@api_view(["GET"])
@permission_classes([HasCap.of("attendance.outlet", "attendance.all")])
def attendance_day_view(request):
    """Each staff member's day at an outlet: in / out, late, left early, leave, remark. ?date=&outlet="""
    from datetime import date as _date
    from people.models import StaffProfile
    from workforce import attendance_day as A
    u = request.user
    try:
        day = _date.fromisoformat(request.query_params.get("date") or timezone.localdate().isoformat())
    except ValueError:
        raise BusinessError("bad_date", "Dates look like 2026-12-31")
    outlet_id = request.query_params.get("outlet") if u.has_cap("attendance.all") else u.outlet_id
    staff = StaffProfile.objects.filter(user__is_active=True).select_related("user", "user__outlet")
    if outlet_id:
        from people.models import Shift
        rostered = Shift.objects.filter(date=day, outlet_id=outlet_id).values("staff_id")
        staff = staff.filter(Q(user__outlet_id=outlet_id) | Q(pk__in=rostered))
    elif not u.has_cap("attendance.all"):
        raise BusinessError("no_outlet", "You're not attached to an outlet", 403)
    staff = list(staff.order_by("user__name"))
    dd = A.days([s.pk for s in staff], day, day)
    rows = []
    for s in staff:
        d = dd.get((s.pk, day))
        if d is None:
            d = {"staff": s.pk, "date": day, "events": [], "shift": None, "remark": None, "leave": None, "first_in": None,
                 "last_out": None, "planned_start": A._t(A.rules()["default_start"], None), "planned_end": A._t(A.rules()["default_end"], None),
                 "late_min": 0, "early_min": 0, "late_excused": False, "early_excused": False, "clocked_in_now": False, "leave_name": ""}
        rows.append(A.as_json(d, s.user.name, getattr(s.user.outlet, "name", "")))
    from workforce import penalty
    return Response({"date": day.isoformat(), "rules": {**A.rules(), "penalty": penalty.rules()}, "rows": rows})


@api_view(["POST"])
@permission_classes([HasCap.of("attendance.outlet", "attendance.all")])
def attendance_remark(request):
    """Outlet manager / admin note on a staff member's day; can excuse lateness or leaving early.
    {staff, date, remark, excuse_late, excuse_early}. Audited."""
    from datetime import date as _date
    from people.models import StaffProfile
    from workforce.models import AttendanceRemark
    u = request.user
    d = request.data
    sp = StaffProfile.objects.select_related("user").filter(pk=d.get("staff")).first()
    if sp is None:
        raise BusinessError("staff_required", "Choose the staff member")
    if sp.user_id == u.pk and not u.has_cap("attendance.all"):
        raise BusinessError("own_record", "Your own record is noted by another manager or HQ", 403)
    if not u.has_cap("attendance.all") and sp.user.outlet_id != u.outlet_id:
        raise BusinessError("forbidden", "Not a staff member of your outlet", 403)
    try:
        day = _date.fromisoformat(str(d.get("date")))
    except ValueError:
        raise BusinessError("bad_date", "Choose the date")
    text = (d.get("remark") or "").strip()
    if not text:
        raise BusinessError("remark_required", "Write the remark (why she was late / left early)")
    m, made = AttendanceRemark.objects.get_or_create(staff=sp, date=day, defaults={"remark": text[:300], "by": u})
    before = None if made else {"remark": m.remark, "excuse_late": m.excuse_late, "excuse_early": m.excuse_early}
    m.remark, m.by = text[:300], u
    m.excuse_late = str(d.get("excuse_late")).lower() in ("1", "true")
    m.excuse_early = str(d.get("excuse_early")).lower() in ("1", "true")
    m.save()
    audit.log("attendance.remark", actor=u, outlet=sp.user.outlet_id, entity="AttendanceRemark", entity_id=m.pk, before=before,
              after={"staff": sp.user.name, "date": str(day), "remark": m.remark, "excuse_late": m.excuse_late,
                     "excuse_early": m.excuse_early})
    return Response({"ok": True})


@api_view(["GET", "PUT"])
@permission_classes([HasCap.of("attendance.outlet", "attendance.all", "hr.manage")])
def attendance_rules(request):
    """When clocking in counts as late and clocking out as leaving early. PUT (HR / HQ):
    {late_grace, early_grace, default_start, default_end}."""
    from django.core.cache import cache
    from core.models import SystemSetting
    from workforce import attendance_day as A
    if request.method == "PUT":
        if not (request.user.has_cap("hr.manage") or request.user.has_cap("attendance.all")
                or request.user.has_cap("payroll.manage")):
            raise BusinessError("forbidden", "Only HR or HQ can change these", 403)
        d, before = request.data, A.rules()
        keys = {"late_grace": "ATTENDANCE_LATE_GRACE_MIN", "early_grace": "ATTENDANCE_EARLY_GRACE_MIN",
                "default_start": "ATTENDANCE_DEFAULT_START", "default_end": "ATTENDANCE_DEFAULT_END",
                "selfie_required": "CLOCK_SELFIE_REQUIRED"}
        for k, key in keys.items():
            if k not in d:
                continue
            v = str(d[k]).strip()
            if k == "selfie_required":
                v = v.lower() in ("1", "true")
            elif k.endswith("grace"):
                if not v.isdigit() or int(v) > 240:
                    raise BusinessError("bad_minutes", "Minutes must be a whole number from 0 to 240")
                v = int(v)
            elif A._t(v, None) is None:
                raise BusinessError("bad_time", "Times look like 10:00")
            SystemSetting.objects.update_or_create(key=key, defaults={"value": v})
            cache.delete(f"setting:{key}")
        from workforce import penalty
        pen = {"penalty_mode": "ATTENDANCE_PENALTY_MODE", "count_early": "ATTENDANCE_PENALTY_COUNT_EARLY",
               "hours_per_day": "ATTENDANCE_PENALTY_HOURS_PER_DAY", "fixed_amount": "ATTENDANCE_PENALTY_FIXED",
               "allowance_amount": "ATTENDANCE_ALLOWANCE_AMOUNT", "allowance_max_lates": "ATTENDANCE_ALLOWANCE_MAX_LATES"}
        if any(k in d for k in pen):
            # these change pay: payroll people only
            if not request.user.has_cap("payroll.manage"):
                raise BusinessError("forbidden", "Only payroll can change the lateness penalty", 403)
            before_pen = penalty.rules()
            for k, key in pen.items():
                if k not in d:
                    continue
                v = d[k]
                if k == "penalty_mode":
                    v = str(v).upper()
                    if v not in penalty.MODES:
                        raise BusinessError("bad_mode", "Choose one of the penalty options")
                elif k == "count_early":
                    v = str(v).lower() in ("1", "true")
                else:
                    try:
                        v = Decimal(str(v or 0))
                    except Exception:
                        raise BusinessError("bad_amount", "Enter a number")
                    if v < 0 or v > 10000 or (k == "hours_per_day" and not (1 <= v <= 24)):
                        raise BusinessError("bad_amount", "That number is out of range")
                    v = int(v) if k == "allowance_max_lates" else str(v)
                SystemSetting.objects.update_or_create(key=key, defaults={"value": v})
                cache.delete(f"setting:{key}")
            audit.log("attendance.penalty", actor=request.user, entity="SystemSetting", entity_id="ATTENDANCE_PENALTY",
                      before={k: v for k, v in before_pen.items() if k != "modes"},
                      after={k: v for k, v in penalty.rules().items() if k != "modes"})
        audit.log("attendance.rules", actor=request.user, entity="SystemSetting", entity_id="ATTENDANCE", before=before,
                  after=A.rules())
    from workforce import penalty
    return Response({**A.rules(), "penalty": penalty.rules()})


@api_view(["POST"])
@permission_classes([IsInternal])
def clock(request):
    sp = request.user.staff_profile
    d = request.data
    outlet = Outlet.objects.filter(pk=d.get("outlet") or str(d.get("qr", "")).split(".")[0]).first()
    if outlet is None:
        raise BusinessError("bad_qr", "That isn't an outlet clock-in code. Scan the QR on the front-desk tablet.")
    kind = str(d.get("kind") or "AUTO").upper()
    if kind == "AUTO":                       # first scan clocks in, the next clocks out (or back from break)
        kind = services.next_kind(sp)
    ev = services.clock(sp, outlet, kind, lat=d.get("lat"), lng=d.get("lng"), accuracy=d.get("accuracy"),
                        ip=client_ip(request), qr=d.get("qr"), device_id=request.headers.get("X-Device-Id"),
                        selfie=request.FILES.get("selfie"), mock_location=str(d.get("mock_location")) == "true")
    return Response({"result": ev.result, "at": ev.at, "checks": ev.checks, "kind": ev.kind, "outlet": outlet.name},
                    status=200 if ev.result == "ACCEPTED" else 403)


class ClockEventSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = ClockEvent
        exclude = ["selfie"]


class AttendanceViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = ClockEventSerializer
    permission_classes = [IsInternal]
    filterset_fields = {"outlet": ["exact"], "result": ["exact"], "at": ["date", "date__gte", "date__lte"]}

    def get_queryset(self):
        return _scope(ClockEvent.objects.select_related("staff__user"), self.request.user, "attendance.all",
                      "attendance.outlet")


class CorrectionSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = AttendanceCorrection
        fields = "__all__"
        read_only_fields = ["staff", "outlet", "status", "decided_by", "decided_at"]


class CorrectionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = CorrectionSerializer
    permission_classes = [IsInternal]

    def get_queryset(self):
        return _scope(AttendanceCorrection.objects.select_related("staff__user"), self.request.user,
                      "attendance.all", "attendance.outlet")

    def perform_create(self, ser):
        u = self.request.user
        ser.save(staff=u.staff_profile, outlet_id=u.outlet_id)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        c = self.get_object()
        u = request.user
        if not (u.has_cap("attendance.all") or (u.has_cap("attendance.outlet") and c.outlet_id == u.outlet_id)) \
                or c.staff.user_id == u.pk:
            raise BusinessError("forbidden", "Manager approval required", 403)
        approve = bool(request.data.get("approve"))
        c.status = AttendanceCorrection.Status.APPROVED if approve else AttendanceCorrection.Status.REJECTED
        c.decided_by, c.decided_at = u, timezone.now()
        c.save()
        if approve:
            ClockEvent.objects.create(staff=c.staff, outlet=c.outlet, kind=c.kind, at=c.at,
                                      result=ClockEvent.Result.CORRECTED, checks={"correction": c.pk, "by": u.pk})
        from core import audit
        audit.log("attendance.correction." + ("approve" if approve else "reject"), outlet=c.outlet_id,
                  entity="AttendanceCorrection", entity_id=c.pk)
        return Response(CorrectionSerializer(c).data)


class DeviceViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_classes = [HasCap.of("attendance.all", "attendance.outlet")]

    class _S(serializers.ModelSerializer):
        user_name = serializers.CharField(source="user.name", read_only=True)

        class Meta:
            model = Device
            fields = ["id", "user", "user_name", "label", "approved", "approved_by", "created_at"]

    serializer_class = _S

    def get_queryset(self):
        qs = Device.objects.select_related("user").order_by("-created_at")
        if self.request.query_params.get("waiting") in ("1", "true"):
            # phones waiting for approval (not the long list of every approved phone)
            qs = qs.filter(approved=False, approved_by__isnull=True, user__is_active=True)
        u = self.request.user
        return qs if u.has_cap("attendance.all") else qs.filter(user__outlet_id=u.outlet_id)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        d = self.get_object()
        d.approved, d.approved_by = True, request.user
        d.save(update_fields=["approved", "approved_by"])
        others = Device.objects.filter(user=d.user).exclude(pk=d.pk)
        others.filter(approved=False, approved_by__isnull=True).delete()     # her other waiting requests are stale
        others.update(approved=False)                                        # one phone per staff: the old one stops
        from core import audit
        audit.log("device.approve", entity="Device", entity_id=d.pk, after={"user": d.user_id, "staff": d.user.name})
        return Response(self._S(d).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """Not her phone (or not needed): remove the request."""
        d = self.get_object()
        if d.approved:
            raise BusinessError("approved", "That phone is in use; approve another phone to replace it")
        from core import audit
        audit.log("device.reject", entity="Device", entity_id=d.pk, after={"user": d.user_id, "staff": d.user.name})
        d.delete()
        return Response({"ok": True})


# ---------------- Leave ----------------
class LeaveTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeaveType
        fields = "__all__"

    def validate_notice_days(self, v):
        if v > 365:
            raise serializers.ValidationError("At most 365 days")
        return v


class LeaveTypeViewSet(viewsets.ModelViewSet):
    serializer_class = LeaveTypeSerializer

    def get_queryset(self):
        from workforce.models import leave_type_order
        return LeaveType.objects.order_by(leave_type_order(), "pk")

    def get_permissions(self):
        return [IsInternal()] if self.action in ("list", "retrieve") else [HasCap.of("hr.manage")()]

    def perform_update(self, serializer):
        before = LeaveTypeSerializer(serializer.instance).data
        obj = serializer.save()
        after = LeaveTypeSerializer(obj).data
        audit.log("leave_type.update", actor=self.request.user, entity="LeaveType", entity_id=obj.pk,
                  before={k: v for k, v in before.items() if after.get(k) != v},
                  after={k: v for k, v in after.items() if before.get(k) != v} | {"code": obj.code})


class LeaveSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    decided_by_name = serializers.CharField(source="decided_by.name", read_only=True, default=None)
    clashes = serializers.SerializerMethodField()

    def get_clashes(self, r):
        """Appointments this leave would leave without a beautician (shown before approving)."""
        if r.status not in (LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED):
            return []
        return [{"id": a.pk, "start": a.start, "client": a.client.user.name, "outlet": a.outlet.name,
                 "standin_requested": a.standin_requested}
                for a in services.leave_clashes(r.staff, r.starts, r.ends)]
    type_name = serializers.CharField(source="leave_type.name", read_only=True)

    class Meta:
        model = LeaveRequest
        fields = "__all__"
        read_only_fields = ["staff", "days", "status", "decided_by", "decided_at"]


class LeaveViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Staff: own leave.  Outlet manager: own outlet's staff.  HQ / HR: everyone.
    Managers and HQ can record leave on a staff member's behalf, approve, reject and cancel it."""
    serializer_class = LeaveSerializer
    permission_classes = [IsInternal]
    filterset_fields = {"status": ["exact", "in"], "staff": ["exact"], "starts": ["gte", "lte"], "ends": ["gte", "lte"]}

    def get_queryset(self):
        qs = LeaveRequest.objects.select_related("staff__user", "leave_type", "decided_by").order_by("-created_at")
        if self.request.query_params.get("mine"):
            return qs.filter(staff__user=self.request.user)
        return _scope(qs, self.request.user, "hr.approve_all", "hr.approve_outlet")

    def _staff(self, staff_id):
        u = self.request.user
        if not staff_id:
            return u.staff_profile
        sp = StaffProfile.objects.select_related("user").get(pk=staff_id)
        if sp.user_id != u.pk and not services._can_approve(u, sp):
            raise BusinessError("forbidden", "Not your outlet's staff", 403)
        return sp

    def create(self, request):
        d = request.data
        staff = self._staff(d.get("staff"))
        req = services.apply_leave(staff, LeaveType.objects.get(pk=d["leave_type"]),
                                   date.fromisoformat(d["starts"]), date.fromisoformat(d["ends"]),
                                   str(d.get("half_day")).lower() == "true", d.get("reason", ""),
                                   request.FILES.get("document"), by=request.user, half=d.get("half", ""))
        if str(d.get("approve")).lower() == "true" and staff.user_id != request.user.pk:
            req = services.decide_leave(req, request.user, True)
        return Response(LeaveSerializer(req).data, status=201)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        return Response(LeaveSerializer(services.decide_leave(self.get_object(), request.user,
                                                              bool(request.data.get("approve")))).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        req = LeaveRequest.objects.select_related("staff__user", "leave_type").get(pk=pk)
        if req.staff.user_id != request.user.pk and not services._can_approve(request.user, req.staff):
            raise BusinessError("forbidden", "Not your outlet's staff", 403)
        return Response(LeaveSerializer(services.cancel_leave(req, request.user, request.data.get("reason", ""))).data)

    @action(detail=False, methods=["get"])
    def balances(self, request):
        return Response(services.leave_balances(self._staff(request.query_params.get("staff"))))

    @action(detail=False, methods=["get"])
    def team(self, request):
        """Leave balances for every staff member the caller manages (this year)."""
        u = request.user
        if not (u.has_cap("hr.approve_all") or u.has_cap("hr.approve_outlet")):
            raise BusinessError("forbidden", "Managers only", 403)
        qs = StaffProfile.objects.select_related("user", "user__outlet").filter(user__is_active=True)
        if not u.has_cap("hr.approve_all"):
            qs = qs.filter(user__outlet_id=u.outlet_id)
        if request.query_params.get("outlet"):
            qs = qs.filter(user__outlet_id=request.query_params["outlet"])
        return Response([{"staff": sp.pk, "name": sp.user.name, "outlet": sp.user.outlet.name if sp.user.outlet else "",
                          "balances": services.leave_balances(sp)} for sp in qs.order_by("user__name")])

    @action(detail=False, methods=["get", "put"])
    def entitlement(self, request):
        """GET ?staff=: a staff member's entitlement for every leave type this year.
        PUT (HQ / HR): {staff, year?, items: [{leave_type, days}]} or a single {staff, leave_type, days}."""
        u = request.user
        if request.method == "GET":
            sp = self._staff(request.query_params.get("staff"))
            return Response(services.leave_balances(sp, int(request.query_params.get("year") or timezone.localdate().year)))
        if not (u.has_cap("hr.manage") or u.has_cap("hr.approve_all") or u.has_cap("users.manage")):
            raise BusinessError("forbidden", "Only HQ or HR can change leave entitlements", 403)
        d = request.data
        sp = StaffProfile.objects.select_related("user").get(pk=d["staff"])
        year = int(d.get("year") or timezone.localdate().year)
        items = d.get("items") or [{"leave_type": d["leave_type"], "days": d["days"]}]
        services.set_entitlements(sp, year, items, by=u)
        return Response(services.leave_balances(sp, year))


# ---------------- Extra hours ----------------
class ClaimSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    appointment_code = serializers.CharField(source="appointment.code", read_only=True)
    appointment_start = serializers.DateTimeField(source="appointment.start", read_only=True)
    appointment_end = serializers.DateTimeField(source="appointment.end", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = ExtraHoursClaim
        fields = "__all__"


class ExtraHoursViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Staff submit claims against an appointment; the system checks the policy; a manager approves."""

    serializer_class = ClaimSerializer
    permission_classes = [IsInternal]
    filterset_fields = ["status"]

    def get_queryset(self):
        qs = ExtraHoursClaim.objects.select_related("staff__user", "appointment").order_by("-created_at")
        if self.request.query_params.get("mine"):
            return qs.filter(staff__user=self.request.user)
        return _scope(qs, self.request.user, "hr.approve_all", "hr.approve_outlet")

    def create(self, request):
        sp = request.user.staff_profile
        appt = Appointment.objects.filter(pk=request.data.get("appointment")).filter(
            Q(therapist=sp) | Q(performer=sp)).first()
        if not appt:
            raise BusinessError("no_appointment", "Select one of your own appointments")
        return Response(ClaimSerializer(services.submit_claim(sp, appt, request.data.get("note", ""))).data, status=201)

    @action(detail=False, methods=["get"])
    def eligible_appointments(self, request):
        sp = request.user.staff_profile
        since = timezone.now() - timezone.timedelta(days=31)
        qs = Appointment.objects.filter(Q(therapist=sp) | Q(performer=sp), start__gte=since, start__lte=timezone.now()) \
            .exclude(pk__in=ExtraHoursClaim.objects.filter(staff=sp).values("appointment")).order_by("-start")[:50]
        return Response([{"id": a.pk, "code": a.code, "start": a.start, "end": a.end, "status": a.status,
                          "client": a.client.user.name} for a in qs.select_related("client__user")])

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        c = services.decide_claim(self.get_object(), request.user, bool(request.data.get("approve")),
                                  request.data.get("verified_minutes"), request.data.get("note", ""))
        return Response(ClaimSerializer(c).data)

    @action(detail=False, methods=["get"])
    def balance(self, request):
        """Own credit balance + history. Deliberately says nothing about conversion eligibility."""
        sp = request.user.staff_profile
        hist = TimeCreditEntry.objects.filter(staff=sp).order_by("-at")[:100]
        return Response({"balance": services.credit_balance(sp),
                         "history": [{"kind": h.kind, "hours": h.hours, "at": h.at} for h in hist]})


class TimeOffSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = TimeOffUse
        fields = "__all__"
        read_only_fields = ["staff", "status", "decided_by", "decided_at"]


class TimeOffViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = TimeOffSerializer
    permission_classes = [IsInternal]

    def get_queryset(self):
        qs = TimeOffUse.objects.select_related("staff__user").order_by("-created_at")
        if self.request.query_params.get("mine"):
            return qs.filter(staff__user=self.request.user)
        return _scope(qs, self.request.user, "hr.approve_all", "hr.approve_outlet")

    def create(self, request):
        d = request.data
        u = services.request_time_off(request.user.staff_profile, d["kind"], date.fromisoformat(d["date"]), d["hours"],
                                      d.get("note", ""))
        return Response(TimeOffSerializer(u).data, status=201)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        return Response(TimeOffSerializer(services.decide_time_off(self.get_object(), request.user,
                                                                   bool(request.data.get("approve")))).data)


# ---------------- HR Admin only: conversion permissions (hidden from employees) ----------------
class PermissionSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = ExtraHoursPermission
        fields = ["id", "staff", "staff_name", "mode", "hourly_rate", "updated_at"]


class ExtraHoursPermissionViewSet(viewsets.ModelViewSet):
    serializer_class = PermissionSerializer
    permission_classes = [HasCap.of("hr.manage")]
    queryset = ExtraHoursPermission.objects.select_related("staff__user")
    http_method_names = ["get", "post", "patch"]

    def perform_create(self, ser):
        p = ser.save(updated_by=self.request.user)
        from core import audit
        audit.log("hr.extra_hours_permission", entity="StaffProfile", entity_id=p.staff_id, after={"mode": p.mode})

    def perform_update(self, ser):
        self.perform_create(ser)

    @action(detail=False, methods=["post"])
    def convert(self, request):
        from people.models import StaffProfile
        today = timezone.localdate()
        item = services.convert_to_pay(StaffProfile.objects.get(pk=request.data["staff"]), request.data["hours"],
                                       request.user, today.year, today.month)
        return Response({"pay_item": item.pk, "amount": item.amount if request.user.has_cap("payroll.view") else None})


@api_view(["GET"])
@permission_classes([HasCap.of("roster.view", "staff.outlet", "staff.manage", "hr.approve_outlet", "hr.approve_all")])
def team_leave(request):
    """Who is on leave / MC: approved leave overlapping ?from=YYYY-MM-DD&to=YYYY-MM-DD (default: next 30 days).
    Outlet staff see their own outlet; HQ sees all (or ?outlet=). Names, type and dates only: never the reason
    or the medical certificate."""
    from datetime import timedelta
    u = request.user
    try:
        start = date.fromisoformat(request.query_params.get("from") or timezone.localdate().isoformat())
        end = date.fromisoformat(request.query_params.get("to") or (start + timedelta(days=30)).isoformat())
    except ValueError:
        raise BusinessError("bad_date", "Dates must be YYYY-MM-DD")
    if (end - start).days > 92:
        raise BusinessError("bad_range", "Choose up to three months at a time.")
    qs = LeaveRequest.objects.filter(status=LeaveRequest.Status.APPROVED, starts__lte=end, ends__gte=start) \
        .select_related("staff__user__outlet", "leave_type").order_by("starts", "staff__user__name")
    if u.has_cap("staff.manage") or u.has_cap("hr.approve_all"):
        if request.query_params.get("outlet"):
            qs = qs.filter(staff__user__outlet_id=request.query_params["outlet"])
    elif u.outlet_id:
        qs = qs.filter(staff__user__outlet_id=u.outlet_id)
    else:
        qs = qs.filter(staff__user=u)
    return Response([{"id": r.pk, "staff": r.staff_id, "name": r.staff.user.name,
                      "outlet": getattr(r.staff.user.outlet, "code", ""), "type": r.leave_type.name,
                      "code": r.leave_type.code, "starts": r.starts, "ends": r.ends, "half_day": r.half_day, "half": r.half,
                      "days": r.days} for r in qs[:500]])


@api_view(["POST"])
@permission_classes([HasCap.of("hr.manage", "users.manage")])
def leave_reset(request):
    """Set leave entitlements (and days carried forward) to 0 for this year — for chosen staff or everyone.
    {staff_ids: [...]} or {all: true}; optional year. Leave already taken stays on record."""
    from django.db import transaction
    from django.utils import timezone

    from core import audit
    from people.models import StaffProfile
    from workforce.models import LeaveEntitlement, LeaveType
    d = request.data
    year = int(d.get("year") or timezone.localdate().year)
    if d.get("all"):
        staff = StaffProfile.objects.filter(user__is_active=True)
    else:
        ids = [int(i) for i in (d.get("staff_ids") or [])]
        if not ids:
            raise BusinessError("staff_required", "Choose who to reset")
        staff = StaffProfile.objects.filter(pk__in=ids)
    if str(d.get("confirm", "")).upper() != "RESET":
        raise BusinessError("confirm_required", "Type RESET to confirm")
    types = list(LeaveType.objects.all())
    before, n = {}, 0
    with transaction.atomic():
        for sp in staff.select_related("user"):
            for lt in types:
                ent, made = LeaveEntitlement.objects.get_or_create(staff=sp, leave_type=lt, year=year,
                                                                   defaults={"days": 0, "carried": 0})
                if not made and (ent.days or ent.carried):
                    before.setdefault(sp.user.name, {})[lt.code] = [str(ent.days), str(ent.carried)]
                    ent.days, ent.carried = 0, 0
                    ent.save(update_fields=["days", "carried"])
            n += 1
        audit.log("leave.reset", actor=request.user, entity="LeaveEntitlement",
                  before={"entitlements": before}, after={"year": year, "staff": n, "all": bool(d.get("all"))})
    return Response({"staff": n, "year": year})


@api_view(["GET"])
@permission_classes([HasCap.of("hr.manage", "users.manage", "hr.approve_all")])
def leave_template(request):
    """Excel template of every staff member's leave entitlements for ?year= (default this year)."""
    from django.http import HttpResponse
    from workforce import leave_import
    year = int(request.query_params.get("year") or timezone.localdate().year)
    resp = HttpResponse(leave_import.template(year),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="leave-entitlements-{year}.xlsx"'
    return resp


@api_view(["POST"])
@permission_classes([HasCap.of("hr.manage", "users.manage", "hr.approve_all")])
def leave_import_view(request):
    """Upload the filled template: file, year?, apply=0 (preview) / 1 (save). Each change is audited."""
    from workforce import leave_import
    f = request.FILES.get("file")
    if not f:
        raise BusinessError("file_required", "Choose the Excel file")
    if f.size > 5 * 1024 * 1024:
        raise BusinessError("too_big", "The file is over 5 MB")
    year = int(request.data.get("year") or timezone.localdate().year)
    return Response(leave_import.run(f.read(), year, request.user,
                                     apply=str(request.data.get("apply", "0")).lower() in ("1", "true")))
