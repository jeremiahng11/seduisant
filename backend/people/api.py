from decimal import Decimal
from django.db import transaction
from django.db.models import Count, Q
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response

from core import audit, conf, currency
from core.errors import BusinessError
from bookings.services import bump_availability
from core.models import Outlet, Role
from core.permissions import HasCap, IsClient, IsInternal
from people.models import Assignment, Client, CommissionGroup, LegacyRecord, PackageBalance, Shift, StaffProfile


class StaffSerializer(serializers.ModelSerializer):
    """Never contains salary or commission amounts."""

    name = serializers.CharField(source="user.name", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)
    outlet = serializers.IntegerField(source="user.outlet_id", read_only=True)
    outlet_name = serializers.CharField(source="user.outlet.name", read_only=True, default=None)
    group_name = serializers.CharField(source="commission_group.name", read_only=True, default=None)

    class Meta:
        model = StaffProfile
        fields = ["id", "name", "role", "outlet", "outlet_name", "position", "is_beautician", "commission_group",
                  "group_name", "team_leader", "is_team_leader", "tl_override_enabled", "tl_override_rate",
                  "qualified_services", "joined", "rating"]

    def to_representation(self, sp):
        data = super().to_representation(sp)
        req = self.context.get("request")
        # Commission set-up (groups, team-leader override) is for HQ only, not for colleagues.
        if req is not None and not req.user.has_cap("commission.rules"):
            for k in ("commission_group", "group_name", "tl_override_enabled", "tl_override_rate"):
                data.pop(k, None)
        return data


class StaffViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    serializer_class = StaffSerializer
    permission_classes = [IsInternal]
    filterset_fields = ["is_beautician", "commission_group"]
    http_method_names = ["get", "patch"]

    def get_queryset(self):
        qs = StaffProfile.objects.select_related("user", "user__outlet", "commission_group").prefetch_related(
            "qualified_services").filter(user__is_active=True)
        outlet = self.request.query_params.get("outlet")
        if outlet:
            from people.outlets import staff_at
            qs = qs.filter(staff_at(outlet)).distinct()
        return qs.order_by("user__name")

    def partial_update(self, request, *args, **kwargs):
        request.user.require("staff.manage")
        if {"tl_override_rate", "tl_override_enabled", "commission_group"} & set(request.data) and \
                not request.user.has_cap("commission.rules"):
            raise BusinessError("forbidden", "Commission settings need commission.rules", 403)
        return super().partial_update(request, *args, **kwargs)


class ClientSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="user.name")
    phone = serializers.SerializerMethodField()
    previous_phones = serializers.SerializerMethodField()
    consultant_match = serializers.SerializerMethodField()

    def get_consultant_match(self, c):
        """No consultant linked yet: the staff member her old-system consultant name points at (if clear)."""
        if c.consultant_id or not c.legacy_consultant:
            return None
        m = self.context.setdefault("_matcher", None)
        if m is None:
            from people.consultants import Matcher
            m = self.context["_matcher"] = Matcher()
        sp = m.match(c.legacy_consultant, getattr(c.home_outlet, "code", ""))
        return {"id": sp.pk, "name": sp.user.name} if sp else None

    consultant_name = serializers.CharField(source="consultant.user.name", default=None, read_only=True)
    relationship = serializers.SerializerMethodField()
    has_app_login = serializers.SerializerMethodField()
    has_password = serializers.SerializerMethodField()
    products_owed = serializers.SerializerMethodField()
    ic_masked = serializers.SerializerMethodField()
    ic_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    referred_by_name = serializers.SerializerMethodField()
    referral_gift = serializers.SerializerMethodField()

    def get_ic_masked(self, c):
        from people.ic import masked
        return masked(c)

    def get_referred_by_name(self, c):
        r = c.referred_by
        return f"{r.user.name} ({r.code})" if r else None

    def get_referral_gift(self, c):
        from people.referral import gift_of
        b = gift_of(c)
        return {"id": b.pk, "service": b.service.name, "sessions_left": b.sessions_left, "expires": b.expires} if b else None

    def validate_legacy_code(self, v):
        from people.client_code import check_free, normalise
        v = normalise(v)
        check_free(v, self.instance.pk if self.instance else None)
        return v

    def validate_referred_by(self, v):
        if v is not None and self.instance is not None and v.pk == self.instance.pk:
            raise serializers.ValidationError("A client can't refer herself")
        return v

    def update(self, instance, validated):
        from people import ic as IC
        from people.referral import maybe_give_gift
        raw = validated.pop("ic_number", None)
        before_ref = instance.referred_by_id
        req = self.context["request"]
        with transaction.atomic():
            if raw is not None:
                had = bool(instance.ic_hash)
                clash = IC.set_ic(instance, raw)
                if clash:
                    raise BusinessError("ic_exists", f"This IC already belongs to {clash.user.name} ({clash.code})", 409,
                                        extra={"client_id": clash.pk})
                audit.log("client.ic_set" if instance.ic_hash else "client.ic_clear", actor=req.user, entity="Client",
                          entity_id=instance.pk, after={"last4": instance.ic_last4, "changed": had})
            before_code = instance.legacy_code
            obj = super().update(instance, validated)
            if obj.legacy_code != before_code:
                audit.log("client.code", actor=req.user, entity="Client", entity_id=obj.pk,
                          before={"code": before_code}, after={"code": obj.legacy_code})
            if obj.referred_by_id != before_ref:
                audit.log("client.referred_by", actor=req.user, entity="Client", entity_id=obj.pk,
                          before={"referred_by": before_ref}, after={"referred_by": obj.referred_by_id})
                maybe_give_gift(obj, req.user)
        return obj

    class Meta:
        model = Client
        fields = ["id", "user", "code", "name", "phone", "previous_phones", "has_app_login", "has_password", "tier", "home_outlet", "consultant", "consultant_name", "consultant_match",
                  "wallet_balance", "deposit_balance", "points", "skin_notes", "marketing_consent", "relationship", "membership_no",
                  "date_of_birth", "source", "first_visit", "legacy_consultant", "outstanding", "products_owed",
                  "legacy_code", "gender", "legacy_last_visit", "legacy_total_sales", "legacy_total_paid",
                  "ic_masked", "ic_number", "referred_by", "referred_by_name", "referral_gift"]
        read_only_fields = ["user", "wallet_balance", "deposit_balance", "points", "outstanding", "legacy_consultant", "membership_no",
                            "legacy_last_visit", "legacy_total_sales", "legacy_total_paid"]

    def get_previous_phones(self, c):
        return [{"phone": h.phone, "used_until": h.used_until, "changed_by": getattr(h.changed_by, "name", "")}
                for h in c.user.phone_history.all()]

    def get_phone(self, c):
        u = self.context["request"].user
        p = c.contact_phone if c.user.phone.startswith("~") else c.user.phone
        if not p or u.has_cap("bookings.outlet") or u.has_cap("bookings.all") or u.role == Role.CLIENT:
            return p
        return p[:4] + "•••" + p[-4:]

    def get_has_app_login(self, c):
        return not c.user.phone.startswith("~")

    def get_has_password(self, c):
        return c.user.has_usable_password()

    def get_products_owed(self, c):
        if self.context.get("view") and getattr(self.context["view"], "action", "") == "list":
            return sum(o.quantity for o in c.products_owed.all() if o.status == "ACTIVE")
        from sales.api import OwedSerializer
        return OwedSerializer(c.products_owed.filter(status="ACTIVE").select_related("product", "outlet")
                              .order_by("sold_at"), many=True).data

    def get_relationship(self, c):
        sp = getattr(self.context["request"].user, "staff_profile", None)
        if not sp:
            return None
        if c.consultant_id == sp.pk:
            return "assigned"
        served = getattr(c, "served_by_me", None)
        return "serviced" if served is None or served else "outlet"



class ClientViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.CreateModelMixin,
                    viewsets.GenericViewSet):
    serializer_class = ClientSerializer
    permission_classes = [IsInternal]
    http_method_names = ["get", "patch", "post"]

    def get_queryset(self):
        u = self.request.user
        from django.db.models import Prefetch
        from core.models import PhoneHistory
        qs = Client.objects.filter(user__deleted_at__isnull=True).select_related("user", "consultant__user", "referred_by__user").prefetch_related(
            "products_owed", Prefetch("user__phone_history", queryset=PhoneHistory.objects.select_related("changed_by")))
        from people.visibility import outlet_q, own_q, scope_for
        scope = scope_for(u)
        q_all = (self.request.query_params.get("q") or "").strip()
        # Clients visit other outlets: any staff member can find a client group-wide by searching (name, phone or code,
        # 3+ characters) and open her profile. Browsing the list without a search stays limited to her scope.
        group_search = (scope in ("OUTLET", "OWN") and bool(conf.get("CLIENT_SEARCH_ALL_OUTLETS"))
                        and (self.action != "list" or len(q_all) >= 3))
        if scope == "ALL" or group_search:
            pass
        elif scope == "OUTLET" and u.has_cap("bookings.outlet"):
            qs = qs.filter(outlet_q(u.outlet_id)).distinct()
        else:
            sp = getattr(u, "staff_profile", None)
            own = own_q(sp) if sp else Q(pk=None)
            q = (self.request.query_params.get("q") or "").strip()
            exact = Q(pk=None)
            if len(q) >= 2 and (u.has_cap("invoices.create") or u.has_cap("sales.pos")):
                # Invoicing: anyone can be found by exact mobile number / client code
                from core.api import normalise_phone
                exact = Q(code__iexact=q) | Q(membership_no__iexact=q)
                digits = "".join(ch for ch in q if ch.isdigit())
                if len(digits) >= 8:
                    phone = normalise_phone(q)
                    exact |= Q(user__phone=phone) | Q(contact_phone=phone) | Q(user__phone_history__phone=phone)
            if scope == "NONE":
                qs = qs.filter(exact).distinct() if self.action == "list" else qs.none()
            elif scope == "OUTLET":
                qs = qs.filter(own | outlet_q(u.outlet_id) | exact).distinct()
            else:
                # OWN: her clients; when invoicing she can also find her outlet's clients by name
                invoicing = len(q) >= 2 and (u.has_cap("invoices.create") or u.has_cap("sales.pos"))
                qs = qs.filter(own | (outlet_q(u.outlet_id) if invoicing else Q(pk=None)) | exact).distinct()
        rel = self.request.query_params.get("relationship")
        if rel == "assigned":
            sp = getattr(u, "staff_profile", None)
            qs = qs.filter(consultant=sp)
        elif rel == "serviced":
            sp = getattr(u, "staff_profile", None)
            qs = qs.filter(Q(appointments__performer=sp) | Q(appointments__therapist=sp)) \
                   .exclude(consultant=sp).distinct()
        if self.request.query_params.get("staff"):
            sid = self.request.query_params["staff"]
            qs = qs.filter(consultant_id=sid)
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(user__name__icontains=q) | Q(user__phone__icontains=q) | Q(contact_phone__icontains=q)
                           | Q(user__phone_history__phone__icontains=q)
                           | Q(code__iexact=q) | Q(membership_no__iexact=q) | Q(legacy_code__icontains=q)).distinct()
        if self.request.query_params.get("has") == "owed":
            qs = qs.filter(products_owed__status="ACTIVE").distinct()
        elif self.request.query_params.get("has") == "outstanding":
            qs = qs.filter(outstanding__gt=0)
        sp = getattr(u, "staff_profile", None)
        if sp is not None:
            from django.db.models import Exists, OuterRef
            from bookings.models import Appointment
            qs = qs.annotate(served_by_me=Exists(Appointment.objects.filter(client=OuterRef("pk")).filter(
                Q(therapist=sp) | Q(performer=sp))))
        return qs.order_by("user__name")

    def partial_update(self, request, *args, **kwargs):
        if not (request.user.has_cap("bookings.outlet") or request.user.has_cap("bookings.all")):
            raise BusinessError("forbidden", "Read only", 403)
        return super().partial_update(request, *args, **kwargs)

    @action(detail=True, methods=["get"])
    def deposits(self, request, pk=None):
        """Her deposit balance and every change to it (paid, used, refunded, returned)."""
        from sales.models import DepositEntry
        c = self.get_object()
        rows = DepositEntry.objects.filter(client=c).select_related("invoice", "by")[:200]
        return Response({"balance": str(c.deposit_balance), "entries": [
            {"at": e.at, "kind": e.get_kind_display(), "amount": str(e.amount), "balance_after": str(e.balance_after),
             "invoice": e.invoice.code if e.invoice else None, "invoice_id": e.invoice_id,
             "by": getattr(e.by, "name", "")} for e in rows]})

    @action(detail=True, methods=["get"], url_path="trial-credits")
    def trial_credits(self, request, pk=None):
        """Paid first trials she can still have taken off a package."""
        from sales.trial_credit import available
        return Response(available(self.get_object().pk))

    @action(detail=True, methods=["get"])
    def ic(self, request, pk=None):
        """The full IC / passport number, for staff who look after clients. Every look is logged."""
        if not (request.user.has_cap("bookings.outlet") or request.user.has_cap("bookings.all")):
            raise BusinessError("forbidden", "Only the front desk, outlet managers and HQ can see the full IC", 403)
        from people.ic import reveal
        c = self.get_object()
        audit.log("client.ic_view", actor=request.user, entity="Client", entity_id=c.pk, after={"last4": c.ic_last4})
        return Response({"ic_number": reveal(c)})

    @action(detail=True, methods=["get"])
    def packages(self, request, pk=None):
        return Response(PackageBalanceSerializer(self.get_object().packages.select_related("service__category", "package")
                                                 .order_by("-created_at"), many=True).data)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """Read-only history from the previous system. ?kind=SALE|PAYMENT|...&page=N (50 per page)."""
        from people.models import LegacyRecord
        c = self.get_object()
        qs = LegacyRecord.objects.filter(client=c)
        counts = dict(qs.values_list("kind").annotate(n=Count("id")).order_by())
        kind = request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind=kind)
        q = (request.query_params.get("find") or "").strip()     # ?q= is the client-list search
        if q:
            from django.db.models import TextField
            from django.db.models.functions import Cast
            qs = qs.annotate(_d=Cast("data", TextField())).filter(
                Q(reference__icontains=q) | Q(description__icontains=q) | Q(staff__icontains=q) | Q(outlet__iexact=q)
                | Q(status__icontains=q) | Q(_d__icontains=q))
        try:
            page = max(1, int(request.query_params.get("page", 1)))
        except ValueError:
            page = 1
        rows = list(qs.order_by("-at", "-id")[(page - 1) * 50: page * 50 + 1])
        return Response({"counts": counts, "labels": dict(LegacyRecord.Kind.choices), "page": page,
                         "has_more": len(rows) > 50, "results": LegacyRecordSerializer(rows[:50], many=True).data})

    @action(detail=True, methods=["get"], url_path=r"history/(?P<rec_id>\d+)")
    def history_item(self, request, pk=None, rec_id=None):
        """One previous-system record in full, the records linked to it (same sales order: the sale, its payments,
        redemptions, treatments) and the package it became in this system."""
        import re
        from django.db.models import TextField
        from django.db.models.functions import Cast
        c = self.get_object()
        rec = LegacyRecord.objects.filter(client=c, pk=rec_id).first()
        if rec is None:
            raise BusinessError("not_found", "That record isn't on this client.", status_code=404)
        mine = LegacyRecord.objects.filter(client=c)
        # order numbers this record points at: its own, plus any value in it that is another record's number
        cand = {str(v).strip() for v in (rec.data or {}).values()
                if isinstance(v, str) and 4 <= len(v.strip()) <= 40 and re.search(r"\d", v) and not re.fullmatch(r"[\d.,\s:/-]+", v)}
        refs = ({rec.reference} if rec.reference else set()) | set(
            mine.filter(reference__in=cand).values_list("reference", flat=True).distinct())
        cond = Q(reference__in=refs)
        if rec.reference:
            cond |= Q(_d__icontains=f'"{rec.reference}"')
        related = list(mine.annotate(_d=Cast("data", TextField())).filter(cond).exclude(pk=rec.pk)
                       .order_by("at", "id")[:100]) if refs else []
        pkgs = PackageBalance.objects.filter(client=c, reference__in=refs).select_related("service", "package") if refs else []
        return Response({"record": LegacyRecordSerializer(rec).data, "labels": dict(LegacyRecord.Kind.choices),
                         "references": sorted(refs), "related": LegacyRecordSerializer(related, many=True).data,
                         "packages": PackageBalanceSerializer(pkgs, many=True).data,
                         "client": {"id": c.pk, "name": c.user.name, "code": c.code}})

    @action(detail=True, methods=["post"], url_path="change-phone",
            permission_classes=[HasCap.of("bookings.outlet", "bookings.all")])
    def change_phone(self, request, pk=None):
        """The client has a new mobile number: she signs in with it from now on (same password)."""
        from core.api import change_login_phone
        c = self.get_object()
        change_login_phone(c.user, request.data.get("phone"), request.user)
        c.refresh_from_db()
        return Response(ClientSerializer(c, context={"request": request}).data)

    @action(detail=False, methods=["post"], permission_classes=[HasCap.of("clients.assign")])
    def assign(self, request):
        """Assign a consultant to clients, or remove their consultant.
        {client_ids: [...], staff_id} sets the consultant; {client_ids, remove: true} clears it.
        Outlet managers: their outlet's clients and staff only."""
        u = request.user
        remove = bool(request.data.get("remove"))
        sp = None
        if not remove:
            sp = StaffProfile.objects.select_related("user").filter(pk=request.data.get("staff_id"), user__is_active=True).first()
            if not sp:
                raise BusinessError("staff_required", "Choose the consultant")
        ids = [int(i) for i in (request.data.get("client_ids") or [])][:2000]
        if not ids:
            raise BusinessError("clients_required", "Choose at least one client")
        clients = Client.objects.filter(pk__in=ids)
        if not u.has_cap("bookings.all"):
            from people.visibility import outlet_q
            if sp and sp.user.outlet_id != u.outlet_id:
                raise BusinessError("forbidden", "You can only assign clients to staff of your outlet", 403)
            if clients.exclude(pk__in=Client.objects.filter(outlet_q(u.outlet_id)).values("pk")).exists():
                raise BusinessError("forbidden", "Some of these clients aren't clients of your outlet", 403)
        with transaction.atomic():
            before = dict(clients.values_list("pk", "consultant_id"))
            n = clients.update(consultant=sp)
            audit.log("client.assign", actor=u, entity="Client",
                      before={"consultants": {str(k): v for k, v in list(before.items())[:500]}},
                      after={"consultant": sp.user.name if sp else None, "staff_id": getattr(sp, "pk", None),
                             "clients": ids[:500], "count": n})
        return Response({"changed": n})

    def create(self, request, *args, **kwargs):
        """Staff add a new client (walk-in, phone enquiry). Optionally give her a temporary app password now."""
        import secrets as _s
        from datetime import date
        from core.api import normalise_phone
        from django.utils import timezone
        from core.models import PhoneHistory, User
        u = request.user
        if not (u.has_cap("bookings.all") or u.has_cap("bookings.outlet")):
            raise BusinessError("forbidden", "Only the front desk, outlet managers and HQ can add clients", 403)
        d = request.data
        name = (d.get("name") or "").strip()
        if len(name) < 2:
            raise BusinessError("bad_name", "Enter the client's name")
        phone = normalise_phone(d.get("phone") or "")
        if not 10 <= len(phone) <= 16:
            raise BusinessError("bad_phone", "Enter a valid mobile number, e.g. 012-345 6789")
        clash = (Client.objects.filter(Q(user__phone=phone) | Q(contact_phone=phone)).select_related("user").first()
                 or Client.objects.filter(user__phone_history__phone=phone).select_related("user").first())
        if clash:
            raise BusinessError("client_exists", f"This number already belongs to {clash.user.name} ({clash.code}). "
                                                 "Search for her instead.", 409, extra={"client_id": clash.pk})
        if User.objects.filter(phone=phone).exists() or PhoneHistory.objects.filter(phone=phone).exists():
            raise BusinessError("phone_taken", "This number belongs to a staff account. Use a different number.", 409)
        outlet_id = d.get("home_outlet") or u.outlet_id
        if outlet_id and not (u.has_cap("bookings.all") or str(outlet_id) == str(u.outlet_id)):
            raise BusinessError("forbidden", "You can only add clients to your own outlet", 403)
        consultant = StaffProfile.objects.filter(pk=d.get("consultant")).first() if d.get("consultant") else None
        dob = None
        if d.get("date_of_birth"):
            try:
                dob = date.fromisoformat(str(d["date_of_birth"]))
            except ValueError:
                raise BusinessError("bad_date", "Date of birth looks wrong")
        email = (d.get("email") or "").strip()[:254]
        referrer = Client.objects.filter(pk=d.get("referred_by")).first() if d.get("referred_by") else None
        from people import ic as IC
        from people.client_code import check_free, normalise as norm_code
        IC.normalise(d.get("ic_number"))            # a wrong format is refused before anything is saved
        cust_code = norm_code(d.get("customer_code"))
        check_free(cust_code)
        with transaction.atomic():
            user = User.objects.create_user(phone, name=name[:120], role=Role.CLIENT, email=email)
            code = f"C{_s.token_hex(3).upper()}"
            while Client.objects.filter(code=code).exists():
                code = f"C{_s.token_hex(3).upper()}"
            c = Client.objects.create(
                user=user, code=code, home_outlet_id=outlet_id or None, consultant=consultant,
                gender=(d.get("gender") or "")[:10], date_of_birth=dob, source=(d.get("source") or "Walk-in")[:30],
                marketing_consent=bool(d.get("marketing_consent")), skin_notes=(d.get("skin_notes") or "")[:2000],
                first_visit=timezone.localdate(), referred_by=referrer, legacy_code=cust_code)
            if d.get("ic_number"):
                clash = IC.set_ic(c, d["ic_number"])
                if clash:
                    raise BusinessError("ic_exists", f"This IC already belongs to {clash.user.name} ({clash.code}). "
                                                     "Search for her instead.", 409, extra={"client_id": clash.pk})
                c.save(update_fields=["ic_number_enc", "ic_last4", "ic_hash"])
            temp = ""
            if d.get("app_password"):
                alphabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
                temp = "".join(_s.choice(alphabet) for _ in range(8))
                user.set_password(temp)
                user.must_change_password = True
                user.save(update_fields=["password", "must_change_password"])
            audit.log("client.create", actor=u, outlet=outlet_id, entity="Client", entity_id=c.pk,
                      after={"code": c.code, "name": name, "phone": phone[:4] + "…" + phone[-3:],
                             "app_password": bool(temp), "customer_code": cust_code, "ic_last4": c.ic_last4, "referred_by": c.referred_by_id})
            if referrer:
                from people.referral import maybe_give_gift
                maybe_give_gift(c, u)
        out = self.get_serializer(Client.objects.select_related("user", "consultant__user").get(pk=c.pk)).data
        return Response({**out, "temporary_password": temp}, status=201)

    @action(detail=True, methods=["post"], url_path="set-password",
            permission_classes=[HasCap.of("bookings.outlet", "bookings.all")])
    def set_password(self, request, pk=None):
        """Front desk gives a member a temporary password (shown once); she must change it at first sign-in."""
        import secrets as _s
        c = self.get_object()
        u = c.user
        if u.phone.startswith("~"):
            raise BusinessError("no_login", "This client shares a phone number with another client. Give her her own "
                                            "mobile number first (Users & roles), then set the password.")
        alphabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
        temp = "".join(_s.choice(alphabet) for _ in range(8))
        u.set_password(temp)
        u.must_change_password = True
        u.failed_logins, u.locked_until = 0, None
        u.save(update_fields=["password", "must_change_password", "failed_logins", "locked_until"])
        audit.log("member.password_reset", actor=request.user, entity="Client", entity_id=c.pk, after={"client": c.code})
        return Response({"phone": u.phone, "temporary_password": temp})

    @action(detail=False, methods=["get", "post"], url_path="legacy-consultants",
            permission_classes=[HasCap.of("clients.assign")])
    def legacy_consultants(self, request):
        """GET: consultant names from the previous system on clients with no consultant yet, how many clients each,
        and the staff member each seems to be. POST {links: [{name, staff_id}]}: assign those clients."""
        from people import consultants
        u = request.user
        base = None
        if not u.has_cap("bookings.all"):                 # outlet managers: their outlet's clients and staff only
            from people.visibility import outlet_q
            base = Client.objects.filter(outlet_q(u.outlet_id))
        if request.method == "GET":
            m = consultants.Matcher()
            rows = []
            for r in consultants.unlinked_names(base):
                sp = m.match(r["legacy_consultant"])
                rows.append({"name": r["legacy_consultant"], "clients": r["n"],
                             "suggested": {"id": sp.pk, "name": sp.user.name} if sp else None})
            return Response(rows)
        done, total = [], 0
        with transaction.atomic():
            for it in request.data.get("links") or []:
                sp = StaffProfile.objects.select_related("user").filter(pk=it.get("staff_id"), user__is_active=True).first()
                if sp and base is not None and sp.user.outlet_id != u.outlet_id:
                    raise BusinessError("forbidden", "You can only assign clients to staff of your outlet", 403)
                if sp and (it.get("name") or "").strip():
                    n = consultants.link(it["name"], sp, request.user, base)
                    total += n
                    done.append({"name": it["name"], "staff": sp.user.name, "clients": n})
        return Response({"linked": total, "rows": done})

    @action(detail=False, methods=["get"], url_path="suggest-code")
    def suggest_code(self, request):
        """?outlet=&name= -> the next customer code in that outlet's pattern (e.g. MPJ228)."""
        from people.client_code import suggest
        return Response({"code": suggest(request.query_params.get("outlet") or request.user.outlet_id,
                                         request.query_params.get("name", ""))})

    @action(detail=False, methods=["get"], url_path="owing", permission_classes=[HasCap.of("sales.pos", "reports.group")])
    def owing(self, request):
        """Clients who still owe money from the previous system — a general balance and / or packages not fully
        paid — for the Sales & Invoices page. Same client visibility as the client list. ?q= to search."""
        from django.db.models import Prefetch, Sum
        from people import package_money
        from people.consultants import Matcher
        matcher = Matcher()
        qs = self.get_queryset().filter(Q(outstanding__gt=0) | Q(packages__client_owing__gt=0)).distinct()
        q = (request.query_params.get("q") or "").strip()
        if q:
            digits = "".join(ch for ch in q if ch.isdigit())
            cond = Q(user__name__icontains=q) | Q(code__icontains=q) | Q(legacy_code__icontains=q) | Q(membership_no__iexact=q)
            if len(digits) >= 6:
                cond |= Q(user__phone__endswith=digits[-8:]) | Q(contact_phone__endswith=digits[-8:])
            qs = qs.filter(cond)
        qs = qs.select_related("user", "home_outlet", "consultant__user").prefetch_related(
            Prefetch("packages", queryset=PackageBalance.objects.filter(client_owing__gt=0).select_related("service", "package"),
                     to_attr="owing_pkgs"))
        rows, gen, pkt = [], Decimal("0"), Decimal("0")
        for c in qs.order_by("user__name")[:1000]:
            pk_owed = sum((b.client_owing for b in c.owing_pkgs), Decimal("0"))
            gen += c.outstanding
            pkt += pk_owed
            rows.append({"id": c.pk, "name": c.user.name, "code": c.code, "phone": "" if (c.user.phone or "").startswith("~") else c.user.phone,
                         "outlet": getattr(c.home_outlet, "name", ""), "consultant": c.consultant_id,
                         "consultant_name": c.consultant.user.name if c.consultant else c.legacy_consultant,
                         "consultant_match": (lambda sp: {"id": sp.pk, "name": sp.user.name} if sp else None)(
                             None if c.consultant_id or not c.legacy_consultant else
                             matcher.match(c.legacy_consultant, getattr(c.home_outlet, "code", ""))),
                         "outstanding": str(c.outstanding),
                         "packages": [{"id": b.pk, "service_name": b.service.name,
                                       "package_name": b.package.name if b.package else (b.note or ""),
                                       "client_owing": str(b.client_owing), "sessions_locked": b.sessions_locked,
                                       "sessions_left": b.sessions_left, "reference": b.reference, "price": str(b.price) if b.price is not None else None,
                                       "money": package_money.summary(b)} for b in c.owing_pkgs]})
        return Response({"rows": rows, "count": len(rows), "general": str(gen), "packages": str(pkt)})

    @action(detail=True, methods=["post"], url_path="balance-payment", permission_classes=[HasCap.of("sales.pos")])
    def balance_payment(self, request, pk=None):
        """Record money received towards what she owes from the previous system — her general balance or a
        package she hadn't finished paying. {amount, method, balance?, also_general?, credit_staff?, ref?}"""
        from sales import balance_payments
        c = self.get_object()
        d = request.data
        staff = StaffProfile.objects.filter(pk=d.get("credit_staff")).first() if d.get("credit_staff") else None
        credits = []
        for cr in (d.get("credits") or []):
            sp = StaffProfile.objects.filter(pk=cr.get("staff_id")).first()
            try:
                share = Decimal(str(cr.get("share")))
            except Exception:
                share = Decimal("0")
            if sp is None or share <= 0:
                raise BusinessError("bad_credit", "Choose a staff member and a share above 0% for each person")
            credits.append((sp, share))
        if credits:
            if len({sp.pk for sp, _ in credits}) != len(credits) or len(credits) > 3:
                raise BusinessError("bad_credit", "Up to 3 different staff can share the credit")
            if sum((sh for _, sh in credits), Decimal("0")) != Decimal("100"):
                raise BusinessError("bad_credit", "The shares must add up to 100%")
        inv, bal, unlocked = balance_payments.record(c, d.get("amount"), str(d.get("method") or "CARD").upper(),
                                                     request.user, balance_id=d.get("balance") or None,
                                                     also_general=str(d.get("also_general")).lower() in ("1", "true"),
                                                     credit_staff=staff, ref=d.get("ref", ""),
                                                     details={k: d.get(k) for k in ("payment_type", "card_type", "bank", "bank_name",
                                                                                     "approval_code", "remarks", "ref") if d.get(k)},
                                                     items=d.get("payments") or None, credits=credits or None)
        c.refresh_from_db()
        return Response({"invoice": inv.code, "invoice_id": inv.pk, "unlocked": unlocked,
                         "outstanding": str(c.outstanding),
                         "package_owing": str(bal.client_owing) if bal else None}, status=201)

    @action(detail=True, methods=["get", "post"], permission_classes=[HasCap.of("clients.adjust_balance")])
    def adjustments(self, request, pk=None):
        """Manual balance adjustments (no invoice; sales, collections and commission unaffected) and their history."""
        from people import adjustments as adj
        c = self.get_object()
        if request.method == "POST":
            adj.adjust(c.pk, request.data, request.user)
            c.refresh_from_db()
        return Response(adj.summary(c))

    @action(detail=True, methods=["post"], url_path=r"packages/(?P<bal_id>\d+)/price",
            permission_classes=[HasCap.of("sales.pos")])
    def package_price(self, request, pk=None, bal_id=None):
        """Staff record a package's total price when it isn't known (e.g. sold in the previous system).
        {price} — empty clears it."""
        raw = request.data.get("price")
        with transaction.atomic():
            bal = PackageBalance.objects.select_for_update().get(pk=bal_id, client=self.get_object())
            if raw in (None, ""):
                price = None
            else:
                try:
                    price = Decimal(str(raw).replace(",", "")).quantize(Decimal("0.01"))
                except Exception:
                    raise BusinessError("bad_price", "Enter the package's total price")
                if price <= 0:
                    raise BusinessError("bad_price", "Enter the package's total price")
                if price < bal.client_owing:
                    raise BusinessError("bad_price", f"The total can't be less than what she still owes "
                                                     f"({currency.fmt(bal.client_owing)})")
            before = {"price": str(bal.price) if bal.price is not None else None}
            bal.price = price
            bal.save(update_fields=["price"])
            audit.log("package.price", actor=request.user, entity="PackageBalance", entity_id=bal.pk, before=before,
                      after={"price": str(price) if price is not None else None, "client": bal.client.code,
                             "owing": str(bal.client_owing)})
        return Response(PackageBalanceSerializer(bal).data)

    @action(detail=True, methods=["post"], url_path=r"packages/(?P<bal_id>\d+)/adjust",
            permission_classes=[HasCap.of("pricing.approve")])
    def adjust_package(self, request, pk=None, bal_id=None):
        """Management adds or removes sessions, e.g. releasing a migrated package once the client has paid."""
        from people.models import SessionLedger
        try:
            delta = int(request.data.get("sessions"))
        except (TypeError, ValueError):
            raise BusinessError("bad_sessions", "Enter how many sessions to add (or a negative number to remove).")
        reason = (request.data.get("reason") or "").strip()
        if not delta or not reason:
            raise BusinessError("bad_sessions", "Enter the number of sessions and a reason.")
        with transaction.atomic():
            bal = PackageBalance.objects.select_for_update().get(pk=bal_id, client=self.get_object())
            if bal.sessions_left + delta < 0:
                raise BusinessError("bad_sessions", f"Only {bal.sessions_left} sessions left to remove.")
            before = {"sessions_left": bal.sessions_left, "sessions_total": bal.sessions_total,
                      "sessions_locked": bal.sessions_locked}
            released = min(bal.sessions_locked, delta) if delta > 0 else 0   # adding releases locked sessions first
            bal.sessions_locked -= released
            bal.sessions_left += delta
            bal.sessions_total = max(bal.sessions_total + max(delta - released, 0), bal.sessions_left + bal.sessions_locked)
            bal.save(update_fields=["sessions_left", "sessions_total", "sessions_locked"])
            SessionLedger.objects.create(balance=bal, delta=delta, kind=SessionLedger.Kind.ADJUST, by=request.user)
            audit.log("package.adjust", actor=request.user, entity="PackageBalance", entity_id=bal.pk, before=before,
                      after={"sessions_left": bal.sessions_left, "sessions_total": bal.sessions_total,
                             "sessions_locked": bal.sessions_locked, "released": released,
                             "reason": reason[:200], "client": bal.client.code, "service": bal.service.sku})
        return Response(PackageBalanceSerializer(bal).data)


class LegacyRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = LegacyRecord
        fields = ["id", "kind", "at", "outlet", "reference", "description", "amount", "qty", "staff", "status", "data"]


@api_view(["GET"])
@permission_classes([HasCap.of("bookings.outlet", "bookings.all")])
def legacy_bookings(request):
    """Appointments still to come that were booked in the previous system. ?outlet=CODE"""
    from datetime import timedelta
    from django.utils import timezone
    qs = LegacyRecord.objects.filter(kind="APPOINTMENT", at__gte=timezone.now() - timedelta(hours=12)) \
        .exclude(status__iregex=r"^(cancelled|no show|completed|started|arrived)$").select_related("client__user")
    u = request.user
    if not u.has_cap("bookings.all"):
        qs = qs.filter(outlet=getattr(u.outlet, "code", "-"))
    elif request.query_params.get("outlet"):
        qs = qs.filter(outlet=request.query_params["outlet"])
    return Response([{**LegacyRecordSerializer(r).data, "client": r.client_id, "client_name": r.client.user.name,
                      "client_code": r.client.code} for r in qs.order_by("at")[:500]])


class PackageBalanceSerializer(serializers.ModelSerializer):
    sessions_booked = serializers.SerializerMethodField()
    sessions_free = serializers.SerializerMethodField()
    service_name = serializers.CharField(source="service.name", read_only=True)
    service_code = serializers.CharField(source="service.sku", read_only=True, default="")
    category = serializers.CharField(source="service.category.name", read_only=True, default="")
    duration_min = serializers.IntegerField(source="service.duration_min", read_only=True, default=None)
    package_name = serializers.CharField(source="package.name", read_only=True, default="")
    bought = serializers.SerializerMethodField()

    def get_bought(self, bal):
        return bal.sold_at or bal.created_at
    money = serializers.SerializerMethodField()

    def get_money(self, bal):
        from people import package_money
        return package_money.summary(bal) if bal.client_owing > 0 or bal.price is not None or \
            bal.payment_lines.exists() else None

    class Meta:
        model = PackageBalance
        fields = ["id", "service", "service_name", "package", "sessions_total", "sessions_left", "sessions_locked",
                  "expires", "source", "value", "client_owing", "price", "reference", "note", "sold_at", "money",
                  "sessions_booked", "sessions_free", "service_code", "category", "duration_min", "package_name", "bought"]

    def get_sessions_booked(self, bal):
        from bookings.services import booked_sessions
        return booked_sessions(bal)

    def get_sessions_free(self, bal):
        """Sessions she can still book (left, minus ones already booked for upcoming visits)."""
        return max(bal.sessions_left - self.get_sessions_booked(bal), 0)


class ShiftSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)
    leave_type = serializers.CharField(source="leave_request.leave_type.name", read_only=True, default=None)
    leave_code = serializers.CharField(source="leave_request.leave_type.code", read_only=True, default=None)
    leave_status = serializers.CharField(source="leave_request.status", read_only=True, default=None)
    outlet_name = serializers.CharField(source="outlet.name", read_only=True, default=None)

    class Meta:
        model = Shift
        fields = "__all__"


class ShiftViewSet(viewsets.ModelViewSet):
    serializer_class = ShiftSerializer
    permission_classes = [IsInternal]
    filterset_fields = {"outlet": ["exact"], "staff": ["exact"], "date": ["gte", "lte", "exact"]}

    def get_queryset(self):
        u = self.request.user
        qs = Shift.objects.select_related("staff__user", "leave_request__leave_type", "outlet")
        at = self.request.query_params.get("at")
        if at:
            # the roster of an outlet: its shifts, plus where its staff (incl. those who also work here) are on other days
            from people.outlets import staff_at
            if not (u.has_cap("staff.manage") or (u.has_cap("staff.outlet") and str(u.outlet_id) == str(at))):
                at = u.outlet_id
            ids = StaffProfile.objects.filter(staff_at(at)).values("pk")
            return qs.filter(Q(outlet_id=at) | Q(staff_id__in=ids))
        if u.has_cap("staff.manage"):
            return qs
        if u.has_cap("staff.outlet"):
            return qs.filter(outlet_id=u.outlet_id)
        if u.has_cap("roster.view") and u.outlet_id:      # read-only: the outlet's published roster
            return qs.filter(Q(outlet_id=u.outlet_id, published=True) | Q(staff__user=u, published=True))
        return qs.filter(staff__user=u, published=True)

    def perform_create(self, ser):
        self._check(ser.validated_data.get("outlet"))
        s = ser.save()
        transaction.on_commit(bump_availability)
        audit.log("roster.set", outlet=s.outlet_id, entity="Shift", entity_id=s.pk, after=ser.data)

    def perform_update(self, ser):
        self._check(ser.validated_data.get("outlet", ser.instance.outlet))
        before = ShiftSerializer(ser.instance).data
        s = ser.save(auto=False)                 # changed by hand: this day no longer follows her usual hours
        transaction.on_commit(bump_availability)
        audit.log("roster.change", outlet=s.outlet_id, entity="Shift", entity_id=s.pk, before=before, after=ser.data)

    @action(detail=False, methods=["post"], url_path="copy-week")
    def copy_week(self, request):
        """Copy one week's roster (Mon–Sun) to another week for an outlet. Leave and existing shifts are kept."""
        from datetime import date as _d, timedelta as _td
        outlet = Outlet.objects.get(pk=request.data["outlet"])
        self._check(outlet)
        src, dst = _d.fromisoformat(request.data["from"]), _d.fromisoformat(request.data["to"])
        made = 0
        for sh in Shift.objects.filter(outlet=outlet, date__gte=src, date__lt=src + _td(days=7)).exclude(kind=Shift.Kind.LEAVE):
            day = dst + (sh.date - src)
            if Shift.objects.filter(staff=sh.staff, date=day).exists():
                continue
            new = Shift.objects.create(staff=sh.staff, outlet=outlet, date=day, kind=sh.kind, start=sh.start, end=sh.end,
                                       published=True)
            audit.log("roster.set", outlet=outlet, entity="Shift", entity_id=new.pk,
                      after=ShiftSerializer(new).data | {"via": "copy week"})
            made += 1
        transaction.on_commit(bump_availability)
        audit.log("roster.copy_week", outlet=outlet, entity="Shift", after={"from": src, "to": dst, "created": made})
        return Response({"created": made})

    # ---------- each staff member's usual working hours (Mon–Sun) ----------
    @action(detail=False, methods=["get", "put"], url_path="work-hours")
    def work_hours(self, request):
        from people import work_hours as W
        outlet = Outlet.objects.get(pk=request.query_params.get("outlet") or request.data.get("outlet"))
        self._check(outlet)
        if request.method == "PUT":
            W.save(outlet, request.data.get("staff") or [], request.user)
        return Response({"staff": W.rows(outlet), "days": W.DAYS})

    @action(detail=False, methods=["get"], url_path="work-hours-template")
    def work_hours_template(self, request):
        from django.http import HttpResponse
        from people import work_hours as W
        outlet = Outlet.objects.get(pk=request.query_params["outlet"])
        self._check(outlet)
        audit.log("staff.work_hours_template", outlet=outlet, entity="StaffProfile")
        resp = HttpResponse(W.template(outlet), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="Working_hours_{outlet.code}.csv"'
        return resp

    @action(detail=False, methods=["post"], url_path="work-hours-upload")
    def work_hours_upload(self, request):
        from people import work_hours as W
        outlet = Outlet.objects.get(pk=request.data.get("outlet"))
        self._check(outlet)
        f = request.FILES.get("file")
        if not f:
            raise BusinessError("no_file", "Choose the working-hours file.")
        dry = str(request.data.get("dry_run", "1")).lower() not in ("0", "false", "no")
        return Response(W.upload(f.read(), outlet, request.user, dry))

    @action(detail=False, methods=["post"], url_path="repeat-week")
    def repeat_week(self, request):
        """Make the week being viewed (Mon–Sun) everyone's usual week: it then repeats every week, automatically."""
        from datetime import date as _d
        from people import work_hours as W
        outlet = Outlet.objects.get(pk=request.data["outlet"])
        self._check(outlet)
        return Response(W.repeat_week(outlet, _d.fromisoformat(request.data["from"]), request.user))

    @action(detail=False, methods=["post"], url_path="fill-from-hours")
    def fill_from_hours(self, request):
        from datetime import date as _d
        from people import work_hours as W
        outlet = Outlet.objects.get(pk=request.data["outlet"])
        self._check(outlet)
        return Response(W.fill_roster(outlet, _d.fromisoformat(request.data["from"]), _d.fromisoformat(request.data["to"]),
                                      request.user))

    # ---------- CSV template: download, fill in Excel, upload ----------
    @action(detail=False, methods=["get"], url_path="template")
    def template(self, request):
        """Roster CSV for one outlet and date range (a week or a month), pre-filled with what's planned."""
        import csv as _csv
        import io as _io
        from datetime import date as _d, timedelta as _td
        from django.http import HttpResponse
        outlet = Outlet.objects.get(pk=request.query_params["outlet"])
        self._check(outlet)
        start, end = _d.fromisoformat(request.query_params["from"]), _d.fromisoformat(request.query_params["to"])
        if not 0 <= (end - start).days <= 62:
            raise BusinessError("bad_range", "Choose up to two months at a time.")
        days = [start + _td(days=i) for i in range((end - start).days + 1)]
        shifts = {(sh.staff_id, sh.date): sh for sh in Shift.objects.filter(outlet=outlet, date__gte=start, date__lte=end)}
        staff = list(StaffProfile.objects.filter(Q(user__outlet=outlet) | Q(shifts__outlet=outlet, shifts__date__gte=start,
                                                                             shifts__date__lte=end))
                     .filter(user__is_active=True).select_related("user").distinct().order_by("user__name"))
        buf = _io.StringIO()
        buf.write("\ufeff")   # so Excel opens it as UTF-8
        w = _csv.writer(buf)
        w.writerow([f"# Roster for {outlet.name} ({outlet.code}), {start:%d %b %Y} to {end:%d %b %Y}. In each cell type "
                    "10:00-19:00 for a working day, SI 10:00-19:00 for a stand-in, OFF for a day off, CLEAR to remove "
                    "the day, or leave it empty to keep it as it is. LEAVE days come from approved leave and can't be "
                    "changed here. Don't change the first two columns or the dates."])
        w.writerow(["Staff code", "Staff name"] + [f"{d:%Y-%m-%d} ({d:%a})" for d in days])
        for sp in staff:
            row = [sp.user.staff_code or "", sp.user.name]
            for d in days:
                sh = shifts.get((sp.pk, d))
                row.append("" if sh is None else _cell(sh))
            w.writerow(row)
        audit.log("roster.template_download", outlet=outlet, entity="Shift", after={"from": start, "to": end})
        resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="Roster_{outlet.code}_{start:%Y-%m-%d}_to_{end:%Y-%m-%d}.csv"'
        return resp

    @action(detail=False, methods=["post"], url_path="upload")
    def upload(self, request):
        """Apply a filled-in roster CSV. dry_run (default) shows what would change; dry_run=0 applies it."""
        from sales.legacy import Rollback
        outlet = Outlet.objects.get(pk=request.data.get("outlet"))
        self._check(outlet)
        f = request.FILES.get("file")
        if not f:
            raise BusinessError("no_file", "Choose the roster file.")
        dry = str(request.data.get("dry_run", "1")).lower() not in ("0", "false", "no")
        report = {"created": 0, "changed": 0, "removed": 0, "unchanged": 0, "problems": [], "notes": [], "dry_run": dry}
        try:
            with transaction.atomic():
                _apply_roster(f.read(), outlet, request.user, report)
                if dry:
                    raise Rollback()
                audit.log("roster.import", outlet=outlet, entity="Shift",
                          after={"file": f.name} | {k: report[k] for k in ("created", "changed", "removed")})
                transaction.on_commit(bump_availability)
        except Rollback:
            pass
        except ValueError as e:
            raise BusinessError("bad_file", str(e))
        return Response(report)

    def perform_destroy(self, instance):
        self._check(instance.outlet)
        audit.log("roster.delete", outlet=instance.outlet_id, entity="Shift", entity_id=instance.pk,
                  before=ShiftSerializer(instance).data)
        instance.delete()
        transaction.on_commit(bump_availability)

    def _check(self, outlet):
        u = self.request.user
        if not (u.has_cap("staff.manage") or (u.has_cap("staff.outlet") and outlet and outlet.pk == u.outlet_id)):
            raise BusinessError("forbidden", "You can only edit your own outlet's roster", 403)


class AssignmentSerializer(serializers.ModelSerializer):
    staff_name = serializers.CharField(source="staff.user.name", read_only=True)

    class Meta:
        model = Assignment
        fields = "__all__"
        read_only_fields = ["created_by"]


class AssignmentViewSet(viewsets.ModelViewSet):
    """Permanent transfer, temporary job or stand-in cover."""

    serializer_class = AssignmentSerializer
    permission_classes = [HasCap.of("staff.manage")]
    queryset = Assignment.objects.select_related("staff__user").order_by("-starts")

    def perform_create(self, ser):
        a = ser.save(created_by=self.request.user)
        if a.kind == Assignment.Kind.PERMANENT:
            a.staff.user.outlet_id = a.outlet_id
            a.staff.user.save(update_fields=["outlet"])
        audit.log("staff.assign", outlet=a.outlet_id, entity="Assignment", entity_id=a.pk,
                  after={"kind": a.kind, "staff": a.staff_id, "from": str(a.starts), "to": str(a.ends)})


class CommissionGroupViewSet(viewsets.ModelViewSet):
    """Commission groups: staff in a group get the group's rates (an individual rate still wins)."""
    permission_classes = [HasCap.of("commission.rules", "staff.manage")]

    class _S(serializers.ModelSerializer):
        members = serializers.SerializerMethodField()
        rules = serializers.SerializerMethodField()

        class Meta:
            model = CommissionGroup
            fields = ["id", "name", "members", "rules"]

        def get_members(self, g):
            people = getattr(g, "members_list", None)
            if people is None:
                people = StaffProfile.objects.filter(commission_group=g).select_related("user").order_by("user__name")
            return [{"id": s.pk, "name": s.user.name} for s in people]

        def get_rules(self, g):
            from compensation.models import CommissionRule
            return CommissionRule.objects.filter(group=g).count()

    serializer_class = _S

    def get_queryset(self):
        from django.db.models import Prefetch
        return CommissionGroup.objects.prefetch_related(
            Prefetch("members", queryset=StaffProfile.objects.select_related("user").order_by("user__name"),
                     to_attr="members_list")).order_by("name")

    def perform_create(self, ser):
        g = ser.save()
        audit.log("commission.group_create", entity="CommissionGroup", entity_id=g.pk, after={"name": g.name})

    def perform_update(self, ser):
        before = ser.instance.name
        g = ser.save()
        audit.log("commission.group_rename", entity="CommissionGroup", entity_id=g.pk, before={"name": before},
                  after={"name": g.name})

    def perform_destroy(self, g):
        from compensation.models import CommissionRule
        if CommissionRule.objects.filter(group=g).exists():
            raise BusinessError("group_has_rules", "Remove this group's rates first")
        n = StaffProfile.objects.filter(commission_group=g).update(commission_group=None)
        audit.log("commission.group_delete", entity="CommissionGroup", entity_id=g.pk, before={"name": g.name, "members": n})
        g.delete()

    @action(detail=True, methods=["post"])
    def members(self, request, pk=None):
        """{staff_ids: [...]} — exactly these people are in the group (each person is in at most one group)."""
        g = self.get_object()
        want = set(int(i) for i in (request.data.get("staff_ids") or []))
        before = set(StaffProfile.objects.filter(commission_group=g).values_list("pk", flat=True))
        moved = list(StaffProfile.objects.filter(pk__in=want - before).exclude(commission_group=None)
                     .values("pk", "commission_group__name"))
        StaffProfile.objects.filter(pk__in=before - want).update(commission_group=None)
        StaffProfile.objects.filter(pk__in=want).update(commission_group=g)
        audit.log("commission.group_members", entity="CommissionGroup", entity_id=g.pk,
                  before={"members": sorted(before)}, after={"members": sorted(want),
                  "moved_from_other_groups": moved})
        return Response(self.get_serializer(self.get_queryset().get(pk=g.pk)).data)


@api_view(["GET"])
@permission_classes([IsClient])
def my_profile(request):
    """Client's own wallet, points and package balances."""
    c = request.user.client
    pkgs = c.packages.select_related("service").order_by("expires")
    owed = c.products_owed.filter(status="ACTIVE").select_related("product", "outlet").order_by("sold_at")
    return Response({"code": c.code, "tier": c.tier, "wallet_balance": str(c.wallet_balance), "points": c.points,
                     "outstanding": str(c.outstanding), "home_outlet": c.home_outlet_id,
                     "packages": PackageBalanceSerializer(pkgs, many=True).data,
                     "products_owed": [{"id": o.id, "product": o.product.name, "quantity": o.quantity,
                                        "outlet": o.outlet.name, "since": o.sold_at} for o in owed]})


def _cell(sh):
    if sh.kind == Shift.Kind.OFF:
        return "OFF"
    if sh.kind == Shift.Kind.LEAVE:
        code = sh.leave_request.leave_type.code if sh.leave_request_id else "LEAVE"
        return f"{code} {sh.half}".strip() if sh.half else code
    t = f"{sh.start:%H:%M}-{sh.end:%H:%M}" if sh.start and sh.end else ""
    return f"SI {t}".strip() if sh.kind == Shift.Kind.STAND_IN else t


def _apply_roster(raw, outlet, by, report):
    import csv as _csv
    import io as _io
    import re as _re
    from datetime import date as _d, datetime as _dt
    text = raw.decode("utf-8-sig", errors="replace")
    rows = [r for r in _csv.reader(_io.StringIO(text)) if r and any(c.strip() for c in r)]
    rows = [r for r in rows if not r[0].lstrip().startswith("#")]
    if not rows or rows[0][0].strip().lower() != "staff code":
        raise ValueError("This isn't a roster template. Download a fresh one from the Duty Roster page.")
    dates = []
    for h in rows[0][2:]:
        try:
            dates.append(_d.fromisoformat(h.strip()[:10]))
        except ValueError:
            raise ValueError(f"The column heading '{h}' should start with a date like 2026-12-21. Don't edit the dates.")
    time_re = _re.compile(r"^(SI\s+)?(\d{1,2})[:.]?(\d{2})\s*-\s*(\d{1,2})[:.]?(\d{2})$", _re.I)
    by_code = {u: sp for u, sp in ((sp.user.staff_code, sp) for sp in StaffProfile.objects.select_related("user")) if u}
    by_name = {sp.user.name.strip().lower(): sp for sp in StaffProfile.objects.select_related("user")}
    for n, r in enumerate(rows[1:], start=3):
        code, name = (r[0].strip() if r else ""), (r[1].strip() if len(r) > 1 else "")
        sp = by_code.get(code) or by_name.get(name.lower())
        if sp is None:
            report["problems"].append(f"Row {n}: no staff member with code '{code}' or name '{name}'")
            continue
        for i, day in enumerate(dates):
            raw_cell = (r[i + 2] if i + 2 < len(r) else "").strip()
            if not raw_cell:
                continue
            cur = Shift.objects.filter(staff=sp, date=day).first()
            val = raw_cell.upper()
            if cur and cur.kind == Shift.Kind.LEAVE:
                if val not in ("LEAVE", _cell(cur).upper()):
                    report["problems"].append(f"{sp.user.name} {day:%d %b}: on approved leave, so '{raw_cell}' was ignored. "
                                              "Cancel the leave first if she's working.")
                continue
            if val == "LEAVE":
                report["problems"].append(f"{sp.user.name} {day:%d %b}: leave can't be added from the roster; record it "
                                          "under Staff Leave & Hours.")
                continue
            before = ShiftSerializer(cur).data if cur else None
            if val == "CLEAR":
                if cur:
                    audit.log("roster.delete", actor=by, outlet=cur.outlet_id, entity="Shift", entity_id=cur.pk,
                              before=before, after={"via": "roster upload"})
                    cur.delete()
                    report["removed"] += 1
                continue
            if val == "OFF":
                kind, start, end = Shift.Kind.OFF, None, None
            else:
                m = time_re.match(raw_cell)
                if not m:
                    report["problems"].append(f"{sp.user.name} {day:%d %b}: '{raw_cell}' isn't understood. "
                                              "Use 10:00-19:00, SI 10:00-19:00, OFF or CLEAR.")
                    continue
                try:
                    start = _dt.strptime(f"{m.group(2)}:{m.group(3)}", "%H:%M").time()
                    end = _dt.strptime(f"{m.group(4)}:{m.group(5)}", "%H:%M").time()
                except ValueError:
                    report["problems"].append(f"{sp.user.name} {day:%d %b}: '{raw_cell}' isn't a real time.")
                    continue
                if end <= start:
                    report["problems"].append(f"{sp.user.name} {day:%d %b}: the end time is before the start time.")
                    continue
                kind = Shift.Kind.STAND_IN if m.group(1) else Shift.Kind.WORK
            if cur and cur.outlet_id == outlet.pk and cur.kind == kind and cur.start == start and cur.end == end:
                report["unchanged"] += 1
                continue
            if cur and cur.outlet_id != outlet.pk:
                report["notes"].append(f"{sp.user.name} {day:%d %b}: was rostered at another outlet; moved to {outlet.code}.")
            sh, made = Shift.objects.update_or_create(staff=sp, date=day, defaults=dict(
                outlet=outlet, kind=kind, start=start, end=end, published=True, auto=False))
            audit.log("roster.set" if made else "roster.change", actor=by, outlet=outlet, entity="Shift", entity_id=sh.pk,
                      before=before, after=ShiftSerializer(sh).data | {"via": "roster upload"})
            report["created" if made else "changed"] += 1
