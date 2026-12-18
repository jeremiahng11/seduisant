"""Demo data so the dashboards and app work out of the box. Safe to run once on an empty database.

    python manage.py seed_demo
All internal demo users share the password printed at the end — change them before going live.
"""
from datetime import date, time, timedelta
from decimal import Decimal as D

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from catalog.models import Category, Package, Product, PromoCampaign, PromoItem, Service, Stock
from compensation.models import CommissionRule, MonthlyTarget, SalaryProfile
from core import pins
from core.models import OperatingHours, Outlet, Role, Room, User
from people.models import Client, CommissionGroup, PackageBalance, Shift, StaffProfile
from workforce.models import Device, ExtraHoursPermission, LeaveEntitlement, LeaveType
from workforce.services import device_hash

PASSWORD = "Seduisant#2026"

CATEGORIES = ["Facial Treatment", "Slimming Program", "Body Treatment", "Aesthetic Technology", "Spa & Relaxation",
              "Body Contouring", "Intimate Care", "Eye Treatment", "Women's Wellness", "Hair Removal", "Skincare"]


class Command(BaseCommand):
    help = "Load demo outlets, staff, services, clients and rules"

    @transaction.atomic
    def handle(self, *args, **opts):
        if Outlet.objects.exists():
            self.stdout.write("Data already present — skipping")
            return
        cats = {n: Category.objects.create(name=n, sort=i) for i, n in enumerate(CATEGORIES)}
        outlets = [
            Outlet.objects.create(code="JB", name="JB Austin Perdana",
                                  address="Ground Floor, Block C-01-G, Austin V Square, Jalan Austin Perdana 2, "
                                          "Taman Austin Perdana, 81100 Johor Bahru, Johor",
                                  phone="+60115351533", latitude=D("1.555000"), longitude=D("103.778000")),
            Outlet.objects.create(code="KL", name="KL Mont Kiara", address="(sample) Mont Kiara, 50480 Kuala Lumpur",
                                  latitude=D("3.170000"), longitude=D("101.650000")),
            Outlet.objects.create(code="SB", name="Subang Jaya", address="(sample) SS15, 47500 Subang Jaya, Selangor",
                                  latitude=D("3.075000"), longitude=D("101.586000")),
        ]
        for o in outlets:
            for wd in range(7):
                OperatingHours.objects.create(outlet=o, weekday=wd, is_open=True, opens=time(10), closes=time(20),
                                              break_start=time(14) if wd < 5 else None,
                                              break_end=time(14, 30) if wd < 5 else None)
            for i in range(1, 5):
                Room.objects.create(outlet=o, name=f"Room {i}")
            pins.ensure_pin(o)

        def svc(sku, name, cat, price, lo, hi, dur, sp, where=outlets, **kw):
            s = Service.objects.create(sku=sku, name=name, category=cats[cat], normal_price=D(price), min_price=D(lo),
                                       max_price=D(hi), duration_min=dur, service_points=D(sp), **kw)
            s.outlets.set(where)
            return s

        mmfu = svc("FC-024", "7D MMFU Treatment", "Facial Treatment", "268", "268", "598", 90, "3")
        peel = svc("FC-010", "Diamond Peel", "Facial Treatment", "268", "238", "398", 90, "3")
        eye = svc("EY-002", "Jade Eye Treatment", "Eye Treatment", "188", "168", "288", 30, "1")
        massage = svc("SP-001", "Cool Massage", "Spa & Relaxation", "128", "118", "198", 60, "2")
        hair = svc("HR-001", "Full Hand Hair Removal", "Hair Removal", "138", "128", "238", 45, "1.5")
        trial = svc("FC-001", "First Trial Facial", "Facial Treatment", "68", "68", "68", 60, "1", one_per_client=True)
        contour = svc("BC-003", "Bodyline Contour Session", "Body Contouring", "498", "448", "698", 90, "4",
                      where=outlets[:2], bookable_in_app=False)
        pk1 = Package.objects.create(sku="PK-PEEL10", name="Diamond Peel × 10", service=peel, sessions=10,
                                     normal_price=D("2280"), min_price=D("2080"), max_price=D("2680"), validity_days=365)
        pk2 = Package.objects.create(sku="PK-MSG5", name="Cool Massage × 5", service=massage, sessions=5,
                                     normal_price=D("560"), min_price=D("520"), max_price=D("640"))
        for p in (pk1, pk2):
            p.outlets.set(outlets)
        mask = Product.objects.create(sku="DH-MASK", name="DH Mask", brand="Séduisant", normal_price=D("188"),
                                      min_price=D("148"), max_price=D("380"))
        lotion = Product.objects.create(sku="EU-005", name="Comedo Lotion 50ml", brand="Eudemic", normal_price=D("199"),
                                        min_price=D("179"), max_price=D("259"))
        for p in (mask, lotion):
            p.outlets.set(outlets)
            for o in outlets:
                Stock.objects.create(product=p, outlet=o, quantity=20)

        senior = CommissionGroup.objects.create(name="Senior Beauticians")
        group = CommissionGroup.objects.create(name="Beauticians")
        CommissionGroup.objects.create(name="Consultants")
        CommissionRule.objects.create(scope="STANDARD", item_type="ANY", rate_percent=D("5"))
        CommissionRule.objects.create(scope="STANDARD", item_type="PRODUCT", rate_percent=D("8"))
        CommissionRule.objects.create(scope="GROUP", group=senior, item_type="SERVICE", rate_percent=D("6"))

        def person(phone, name, role, outlet=None, beautician=False, grp=None, code=None):
            u = User.objects.create_user(phone, PASSWORD, name=name, role=role, outlet=outlet, staff_code=code,
                                         is_staff=role == Role.OWNER, is_superuser=role == Role.OWNER)
            sp = StaffProfile.objects.create(user=u, is_beautician=beautician, commission_group=grp,
                                             position=role.label if hasattr(role, "label") else role,
                                             joined=date(2022, 1, 3))
            return u, sp

        jb, kl, sb = outlets
        person("+60120000001", "Owner", Role.OWNER, code="SJ-0001")
        person("+60120000002", "Jessy S.J.", Role.HQ_ADMIN, code="SJ-0002")
        person("+60120000003", "Hana HR", Role.HR_ADMIN, code="SJ-0003")
        person("+60120000004", "Alvin T. (Accounts)", Role.ACCOUNTS, code="SJ-0004")
        _, mandy = person("+60120000010", "Mandy K.", Role.OUTLET_MANAGER, jb, True, senior, "SJ-0010")
        person("+60120000011", "Karen L.", Role.OUTLET_MANAGER, kl, True, senior, "SJ-0011")
        person("+60120000012", "Nora H. (Front Desk)", Role.FRONT_DESK, jb, code="SJ-0012")
        _, cindy = person("+60120000020", "Cindy M.P.", Role.STAFF, jb, True, senior, "SJ-0020")
        _, wendy = person("+60120000021", "Wendy T.", Role.STAFF, jb, True, group, "SJ-0021")
        _, aisyah = person("+60120000022", "Aisyah Z.", Role.STAFF, sb, True, group, "SJ-0022")
        _, priya = person("+60120000023", "Priya R.", Role.STAFF, kl, True, group, "SJ-0023")
        mandy.is_team_leader = cindy.is_team_leader = True
        mandy.tl_override_enabled, mandy.tl_override_rate = True, D("2")
        mandy.save()
        cindy.save()
        for s in (cindy, wendy):
            s.team_leader = mandy
            s.save()
        priya.qualified_services.set([hair, eye])

        today = timezone.localdate()
        for sp in StaffProfile.objects.filter(is_beautician=True, user__outlet__isnull=False):
            Device.objects.create(user=sp.user, device_hash=device_hash(f"demo-{sp.user.phone}"), label="Demo phone",
                                  approved=True)
            MonthlyTarget.objects.create(staff=sp, year=today.year, month=today.month, amount=D("20000"))
            SalaryProfile.objects.create(staff=sp, basic_salary=D("2400"), fixed_allowance=D("150"),
                                         effective_from=date(today.year, 1, 1))
            ExtraHoursPermission.objects.create(staff=sp, mode="TIME_OFF_ONLY")
            for k in range(-3, 15):
                d = today + timedelta(days=k)
                Shift.objects.create(staff=sp, outlet_id=sp.user.outlet_id, date=d, kind="WORK", start=time(10),
                                     end=time(19), published=True)
        ExtraHoursPermission.objects.filter(staff=cindy).update(mode="TIME_OFF_OR_PAY", hourly_rate=D("15"))

        lt = {}
        for code, name, paid, doc, days, prorate in [
            ("AL", "Annual leave", True, False, 14, False), ("MC", "Medical leave (MC)", True, True, 14, True),
            ("UL", "Unpaid leave", False, False, 0, True), ("HL", "Hospitalisation leave", True, True, 60, False),
            ("OIL", "Off in-lieu", True, False, 0, False), ("EL", "Emergency leave", True, False, 3, False),
            ("ML", "Maternity leave", True, True, 98, False)]:
            lt[code] = LeaveType.objects.update_or_create(code=code, defaults=dict(
                name=name, paid=paid, needs_document=doc, default_days=D(days), prorates_commission=prorate))[0]
        for sp in StaffProfile.objects.all():
            for code in ("AL", "MC", "EL", "HL"):
                LeaveEntitlement.objects.update_or_create(staff=sp, leave_type=lt[code], year=today.year,
                                                          defaults={"days": lt[code].default_days})

        promo = PromoCampaign.objects.create(name="Year-end DH Mask promo", starts=today - timedelta(days=1),
                                             ends=today + timedelta(days=30),
                                             authorised_by=User.objects.get(phone="+60120000001"), authorised_at=timezone.now())
        PromoItem.objects.create(campaign=promo, product=mask, promo_price=D("68"))

        for i, (name, phone) in enumerate([("Tess Ong", "+60123381029"), ("Angie Ng", "+60123385530"),
                                           ("Lim Siew Li", "+60123382290")]):
            u = User.objects.create_user(phone, name=name, role=Role.CLIENT)
            c = Client.objects.create(user=u, code=f"KJO{76 + i:03d}", tier="Gold" if i == 0 else "Member",
                                      home_outlet=jb, consultant=cindy)
            PackageBalance.objects.create(client=c, package=pk2, service=massage, sessions_total=5, sessions_left=3)
            PackageBalance.objects.create(client=c, package=pk1, service=peel, sessions_total=10, sessions_left=7,
                                          expires=today + timedelta(days=200))
        self.stdout.write(self.style.SUCCESS(
            f"Seeded. Internal demo password: {PASSWORD}  (owner +60120000001, HQ admin +60120000002, "
            "HR +60120000003, accounts +60120000004, JB manager +60120000010, front desk +60120000012, "
            "beautician +60120000020). Client: +60123381029 (OTP only)."))
