from datetime import date, timedelta

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from bookings import services
from bookings.models import Appointment, AppointmentItem, TreatmentConfirmation
from catalog.models import Service
from core.errors import BusinessError
from core.models import Outlet, Role
from people.models import Client, StaffProfile


class ItemSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)
    sessions_left = serializers.IntegerField(source="package_balance.sessions_left", default=None, read_only=True)

    class Meta:
        model = AppointmentItem
        fields = ["id", "service", "service_name", "package_balance", "price", "service_points", "sp_status",
                  "sp_verified_at", "sessions_left"]


class ConfirmationSerializer(serializers.ModelSerializer):
    class Meta:
        model = TreatmentConfirmation
        exclude = ["appointment"]


class AppointmentSerializer(serializers.ModelSerializer):
    items = ItemSerializer(many=True, read_only=True)
    confirmation = ConfirmationSerializer(read_only=True)
    client_name = serializers.CharField(source="client.user.name", read_only=True)
    client_code = serializers.CharField(source="client.code", read_only=True)
    therapist_name = serializers.CharField(source="therapist.user.name", read_only=True, default="Beautician to be assigned")
    performer_name = serializers.CharField(source="performer.user.name", default=None, read_only=True)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    client_wallet = serializers.DecimalField(source="client.wallet_balance", max_digits=10, decimal_places=2, read_only=True)
    client_deposit = serializers.DecimalField(source="client.deposit_balance", max_digits=10, decimal_places=2, read_only=True)
    client_has_app = serializers.SerializerMethodField()

    def get_client_has_app(self, a):
        return not a.client.user.phone.startswith("~") and a.client.user.has_usable_password()

    class Meta:
        model = Appointment
        fields = ["id", "code", "client", "client_name", "client_code", "outlet", "outlet_name", "therapist", "therapist_name",
                  "performer", "performer_name", "room", "start", "end", "status", "status_label", "source", "same_day",
                  "amount_due", "payment_due_at", "paid_at", "standin_requested", "notes", "items", "confirmation",
                  "cancel_reason", "client_wallet", "client_deposit", "client_has_app"]


class AppointmentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = AppointmentSerializer
    filterset_fields = {"outlet": ["exact"], "status": ["exact", "in"], "start": ["gte", "lte", "date"],
                        "therapist": ["exact"]}

    def get_queryset(self):
        qs = self._scoped()
        q = (self.request.query_params.get("q") or "").strip()
        if q and self.action == "list" and self.request.user.role != Role.CLIENT:
            digits = "".join(ch for ch in q if ch.isdigit())
            cond = (Q(code__icontains=q) | Q(client__code__icontains=q) | Q(client__user__name__icontains=q)
                    | Q(client__legacy_code__icontains=q) | Q(therapist__user__name__icontains=q)
                    | Q(items__service__name__icontains=q))
            if len(digits) >= 6:
                cond |= Q(client__user__phone__endswith=digits[-8:]) | Q(client__contact_phone__endswith=digits[-8:])
            qs = qs.filter(cond).distinct()
        return qs

    def _scoped(self):
        u = self.request.user
        qs = Appointment.objects.select_related(
            "client__user", "therapist__user", "performer__user", "outlet", "confirmation"
        ).prefetch_related("items__service", "items__package_balance")
        if u.role == Role.CLIENT:
            return qs.filter(client__user=u).order_by("-start")
        if u.has_cap("bookings.all"):
            return qs
        if u.has_cap("bookings.outlet"):
            return qs.filter(outlet_id=u.outlet_id)
        sp = getattr(u, "staff_profile", None)
        return qs.filter(Q(therapist=sp) | Q(performer=sp))

    def create(self, request):
        d = request.data
        u = request.user
        if u.role == Role.CLIENT:
            client = u.client
        else:
            client = Client.objects.get(pk=d["client"])
        start = parse_datetime(d["start"])
        if start is None:
            raise BusinessError("bad_start", "Invalid start time")
        appt = services.create_booking(
            client=client, outlet=Outlet.objects.get(pk=d["outlet"]), therapist=StaffProfile.objects.get(pk=d["therapist"]) if d.get("therapist") else None,
            start=start, items=d.get("items") or [], by=u, pin=d.get("pin"), standin_requested=bool(d.get("standin_requested")),
            notes=d.get("notes", ""), end=parse_datetime(d["end"]) if d.get("end") else None,
            backdate=bool(d.get("backdate")))
        return Response(self.get_serializer(appt).data, status=201)

    @action(detail=False, methods=["get"])
    def board(self, request):
        """Who's booked today / upcoming at an outlet. Every staff member sees her outlet's board (who, what, when);
        HQ chooses any outlet. ?outlet=&from=YYYY-MM-DD&to=YYYY-MM-DD (up to a year ahead)."""
        from datetime import date as _date
        u = request.user
        if u.role == Role.CLIENT:
            raise BusinessError("forbidden", "Staff only", 403)
        if not any(u.has_cap(c) for c in ("bookings.all", "bookings.outlet", "bookings.own", "roster.view")):
            raise BusinessError("forbidden", "No access", 403)
        p = request.query_params
        today = timezone.localdate()
        try:
            d_from = _date.fromisoformat(p["from"]) if p.get("from") else today
            d_to = _date.fromisoformat(p["to"]) if p.get("to") else d_from
        except ValueError:
            raise BusinessError("bad_date", "Dates must look like 2026-12-31")
        if d_to < d_from or (d_to - d_from).days > 366:
            raise BusinessError("bad_date", "Choose up to 12 months")
        outlet = p.get("outlet")
        if not (u.has_cap("bookings.all") or u.has_cap("reports.group")):
            outlet = u.outlet_id
            if not outlet:
                raise BusinessError("no_outlet", "You're not attached to an outlet", 403)
        qs = Appointment.objects.select_related("client__user", "therapist__user", "performer__user", "outlet") \
            .prefetch_related("items__service", "invoices").filter(start__date__gte=d_from, start__date__lte=d_to) \
            .exclude(status__in=[Appointment.Status.RELEASED]).order_by("start")
        if outlet:
            qs = qs.filter(outlet_id=outlet)
        full = u.has_cap("bookings.all") or u.has_cap("bookings.outlet")
        rows = []
        LIMIT = 5000
        page = list(qs[:LIMIT + 1])
        for a in page[:LIMIT]:
            inv_due = [i for i in a.invoices.all() if i.status == "UNPAID"]
            rows.append({"id": a.id, "code": a.code, "start": a.start, "end": a.end, "status": a.status,
                         "status_label": a.get_status_display(), "outlet": a.outlet.name, "outlet_id": a.outlet_id,
                         "client": a.client.user.name, "client_code": a.client.code,
                         "phone": (a.client.user.phone if full and not (a.client.user.phone or "").startswith("~") else ""),
                         "treatments": [i.service.name for i in a.items.all()],
                         "beautician": a.doer.user.name if a.doer else "Pending", "beautician_id": a.doer.pk if a.doer else None,
                         "unpaid": bool((a.amount_due and not a.paid_at) or inv_due),
                         "amount_due": str(a.amount_due if a.amount_due and not a.paid_at else
                                           sum((i.total - i.paid_amount for i in inv_due), 0)),
                         "source": a.source, "notes": a.notes if full else ""})
        return Response({"from": d_from, "to": d_to, "outlet": outlet, "rows": rows, "truncated": len(page) > LIMIT})

    @action(detail=False, methods=["get"])
    def upcoming(self, request):
        """Next appointments for the dashboard: own bookings for beauticians, the outlet for managers/desk, all for HQ."""
        if request.user.role == Role.CLIENT:
            raise BusinessError("forbidden", "Staff only", 403)
        now = timezone.now()
        hours = min(int(request.query_params.get("hours", 24)), 72)
        qs = self.get_queryset().filter(start__gte=now - timedelta(minutes=15), start__lte=now + timedelta(hours=hours),
                                        status__in=[Appointment.Status.AWAITING_PAYMENT, Appointment.Status.CONFIRMED,
                                                    Appointment.Status.CHECKED_IN])
        if request.query_params.get("mine"):
            sp = getattr(request.user, "staff_profile", None)
            qs = qs.filter(Q(therapist=sp, performer__isnull=True) | Q(performer=sp))
        if request.query_params.get("outlet"):
            qs = qs.filter(outlet_id=request.query_params["outlet"])
        return Response(self.get_serializer(qs.order_by("start")[:12], many=True).data)

    def _act(self, fn, *args, **kwargs):
        appt = fn(self.get_object(), *args, **kwargs)
        appt.refresh_from_db()
        return Response(self.get_serializer(appt).data)

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        from sales.payments import provider
        appt = self.get_object()
        if request.user.is_internal:
            # Payment taken at the outlet (card terminal, cash, DuitNow QR): record it, no online checkout.
            if not (request.user.has_cap("bookings.all") or request.user.has_cap("bookings.outlet")
                    or request.user.has_cap("sales.pos")):
                raise BusinessError("forbidden", "Only the outlet desk can record payments", 403)
            method = request.data.get("method", "CARD")
            items = request.data.get("payments") or None
            if not items and method not in ("CARD", "CASH", "DUITNOW", "EWALLET", "WALLET", "DEPOSIT"):
                raise BusinessError("bad_method", "Payment method must be card, cash, DuitNow, e-wallet or wallet")
            return self._act(services.pay_booking, request.user, method, request.data.get("ref", "") or "desk",
                             items=items, rounding=request.data.get("rounding"))
        checkout = provider().checkout(appt, request.data.get("method", "FPX"))
        if checkout.get("completed"):
            return self._act(services.pay_booking, request.user, request.data.get("method", "FPX"), checkout["ref"])
        return Response(checkout)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._act(services.cancel_booking, request.user, request.data.get("reason", ""), request.data.get("pin"))

    @action(detail=True, methods=["post"])
    def reschedule(self, request, pk=None):
        th = StaffProfile.objects.filter(pk=request.data.get("therapist")).first()
        return self._act(services.reschedule, request.user, parse_datetime(request.data["start"]),
                         request.data.get("pin"), th)

    @action(detail=True, methods=["post"])
    def checkin(self, request, pk=None):
        return self._act(services.check_in, request.user)

    @action(detail=True, methods=["post"], url_path="no-show")
    def no_show(self, request, pk=None):
        return self._act(services.mark_no_show, request.user, str(request.data.get("note", ""))[:200])

    @action(detail=True, methods=["post"])
    def standin(self, request, pk=None):
        if request.user.role == Role.CLIENT:
            appt = self.get_object()
            Appointment.objects.filter(pk=appt.pk).update(standin_requested=True)
            return Response(self.get_serializer(Appointment.objects.get(pk=appt.pk)).data)
        return self._act(services.assign_standin, StaffProfile.objects.get(pk=request.data["staff"]), request.user,
                         request.data.get("pin"))

    @action(detail=True, methods=["post"], url_path="assign-beautician")
    def assign_beautician(self, request, pk=None):
        th = StaffProfile.objects.select_related("user").filter(pk=request.data.get("therapist"), user__is_active=True).first()
        if th is None:
            raise BusinessError("therapist_required", "Choose the beautician")
        return self._act(services.assign_beautician, request.user, th)

    @action(detail=True, methods=["post"], url_path="beautician-confirm")
    def beautician_confirm(self, request, pk=None):
        return self._act(services.beautician_confirm, request.user)

    @action(detail=True, methods=["post"], url_path="add-sessions")
    def add_sessions(self, request, pk=None):
        return self._act(services.add_sessions, request.user, request.data.get("balances") or [])

    @action(detail=True, methods=["post"], url_path="client-confirm-desk")
    def client_confirm_desk(self, request, pk=None):
        return self._act(services.client_confirm_at_desk, request.user, str(request.data.get("phone_last4", "")))

    @action(detail=True, methods=["post"], url_path="client-confirm")
    def client_confirm(self, request, pk=None):
        return self._act(services.client_confirm, request.user)

    @action(detail=True, methods=["post"], url_path="client-dispute")
    def client_dispute(self, request, pk=None):
        return self._act(services.client_dispute, request.user, request.data.get("reason", ""))

    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        return self._act(services.resolve_flag, request.user, bool(request.data.get("verified")),
                         request.data.get("note", ""))

    @action(detail=False, methods=["get"])
    def flagged(self, request):
        request.user.require("confirmations.review")
        qs = self.get_queryset().filter(status=Appointment.Status.FLAGGED)
        return Response(self.get_serializer(qs[:200], many=True).data)


@api_view(["GET"])
@permission_classes([AllowAny])
def availability(request):
    p = request.query_params
    outlet = Outlet.objects.get(pk=p["outlet"])
    service = Service.objects.get(pk=p["service"])
    day = date.fromisoformat(p["date"])
    if day <= timezone.localdate() and not (request.user.is_authenticated and request.user.is_internal):
        return Response({"slots": [], "note": "Same-day bookings are made by the outlet."})
    th = StaffProfile.objects.filter(pk=p.get("therapist")).first() if p.get("therapist") else None
    try:
        minutes = min(max(int(p.get("minutes") or 0), 0), 720)
    except ValueError:
        minutes = 0
    slots = services.availability(outlet, service, day, th, minutes=minutes or None)
    names = dict(StaffProfile.objects.filter(pk__in={s for x in slots for s in x["staff"]})
                 .values_list("pk", "user__name"))
    return Response({"slots": slots, "staff": names})
