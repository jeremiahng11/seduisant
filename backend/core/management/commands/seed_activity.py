"""Create realistic same-week activity on top of seed_demo (bookings, a disputed treatment, claims, requests)."""
from datetime import datetime, time, timedelta
from decimal import Decimal as D

from django.core.management.base import BaseCommand
from django.utils import timezone

from bookings import services as bk
from bookings.models import Appointment, AppointmentItem
from catalog.models import Product, Service
from core import pins
from core.models import Outlet, Role, User
from people.models import Client, PackageBalance
from sales import services as sales
from workforce import services as wf
from workforce.models import ClockEvent, LeaveType


def at(days, h, m=0):
    return datetime.combine(timezone.localdate() + timedelta(days=days), time(h, m), tzinfo=timezone.get_current_timezone())


class Command(BaseCommand):
    help = "Demo activity for screenshots and walkthroughs"

    def handle(self, *a, **k):
        jb = Outlet.objects.get(code="JB")
        u = {x.phone: x for x in User.objects.all()}
        owner, mgr, desk = u["+60120000001"], u["+60120000010"], u["+60120000012"]
        cindy, wendy, mandy = u["+60120000020"].staff_profile, u["+60120000021"].staff_profile, mgr.staff_profile
        clients = list(Client.objects.select_related("user"))
        s = {x.sku: x for x in Service.objects.all()}

        def appt(client, staff, start, sku, status, pkg=False):
            svc = s[sku]
            bal = PackageBalance.objects.filter(client=client, service=svc, sessions_left__gt=0).first() if pkg else None
            a = Appointment.objects.create(code=f"D{start:%d%H%M}{staff.pk}", client=client, outlet=jb, therapist=staff,
                                           start=start, end=start + timedelta(minutes=svc.duration_min), status=status,
                                           source="APP", amount_due=0 if bal else svc.normal_price,
                                           paid_at=timezone.now() if status != "AWAITING_PAYMENT" else None)
            AppointmentItem.objects.create(appointment=a, service=svc, package_balance=bal,
                                           price=0 if bal else svc.normal_price, service_points=svc.service_points)
            return a

        tess, angie, lim = clients[0], clients[1], clients[2]
        # Today
        appt(tess, cindy, at(0, 10), "FC-010", "CHECKED_IN", pkg=True)
        appt(angie, cindy, at(0, 13), "FC-024", "CONFIRMED")
        appt(lim, wendy, at(0, 11), "SP-001", "CONFIRMED", pkg=True)
        appt(angie, wendy, at(0, 15, 30), "EY-002", "CONFIRMED")
        appt(lim, mandy, at(0, 12), "HR-001", "CONFIRMED")
        # Staff-made booking awaiting payment
        bk.create_booking(client=angie, outlet=jb, therapist=cindy, start=at(3, 14), items=[{"service_id": s["FC-024"].pk}], by=desk)
        bk.create_booking(client=lim, outlet=jb, therapist=wendy, start=at(4, 11), items=[{"service_id": s["SP-001"].pk}], by=desk)
        # A disputed treatment yesterday
        d = appt(tess, wendy, at(-1, 16), "FC-010", "CHECKED_IN", pkg=True)
        bk.beautician_confirm(d, wendy.user)
        bk.client_dispute(d, tess.user, "I only had a short facial, not the full Diamond Peel")
        # A verified one
        v = appt(lim, cindy, at(-1, 11), "FC-010", "CHECKED_IN", pkg=True)
        bk.beautician_confirm(v, cindy.user)
        bk.client_confirm(v, lim.user)
        # Sales today
        mask = Product.objects.get(sku="DH-MASK")
        inv = sales.create_invoice(outlet=jb, client=tess, channel="POS", by=desk, lines=[
            {"item_type": "SERVICE", "item_id": s["FC-024"].pk, "unit_price": "398", "credits": [{"staff_id": cindy.pk, "share": 60}, {"staff_id": wendy.pk, "share": 40}]},
            {"item_type": "PRODUCT", "item_id": mask.pk, "unit_price": "188", "credits": [{"staff_id": cindy.pk, "share": 100}]}])
        sales.mark_paid(inv, "CARD", inv.total)
        sales.create_invoice(outlet=jb, client=angie, channel="POS", by=desk, lines=[
            {"item_type": "PRODUCT", "item_id": mask.pk, "unit_price": "120", "reason": "Regular client, bought 3",
             "credits": [{"staff_id": wendy.pk, "share": 100}]}])
        # Extra hours: yesterday overran
        late = appt(angie, cindy, at(-1, 18, 15), "FC-024", "COMPLETED")
        ClockEvent.objects.create(staff=cindy, outlet=jb, kind="IN", at=at(-1, 9, 52), result="ACCEPTED", checks={})
        ClockEvent.objects.create(staff=cindy, outlet=jb, kind="OUT", at=at(-1, 20, 5), result="ACCEPTED", checks={})
        wf.submit_claim(cindy, late, "Client arrived late, finished 19:45")
        # Attendance today
        for sp, hh, mm in ((cindy, 9, 24), (wendy, 9, 51), (mandy, 9, 18)):
            ClockEvent.objects.create(staff=sp, outlet=jb, kind="IN", at=at(0, hh, mm), result="ACCEPTED",
                                      checks={"location": {"ok": True, "detail": "18 m from outlet"}, "qr": {"ok": True, "detail": "Live outlet QR"}})
        ClockEvent.objects.create(staff=wendy, outlet=jb, kind="IN", at=at(0, 8, 58), result="BLOCKED",
                                  checks={"location": {"ok": False, "detail": "6200 m from outlet"}, "network": {"ok": False, "detail": "Not on the outlet network"},
                                          "qr": {"ok": False, "detail": "QR missing or expired"}})
        # Leave + PIN request
        wf.apply_leave(wendy, LeaveType.objects.get(code="AL"), at(9, 0).date(), at(9, 0).date(), reason="Family matter")
        pins.request_pin(mgr, "Same-day booking for a walk-in client")
        self.stdout.write(self.style.SUCCESS("Demo activity created"))
