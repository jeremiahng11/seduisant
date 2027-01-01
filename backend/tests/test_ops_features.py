"""Currency, staff booking notifications, transactions, leave & roster management, full audit trail."""
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.utils import timezone

from bookings import services as bk
from bookings.models import Appointment
from core.models import AuditLog, Notification
from tests.conftest import at, user

pytestmark = pytest.mark.django_db


# ---------------- Currency ----------------
def test_currency_defaults_to_myr_and_hq_can_switch_to_sgd(api, hq, manager):
    assert api().get("/api/config").json()["code"] == "MYR"
    assert api(manager).put("/api/config", {"currency": "SGD"}, format="json").status_code == 403
    r = api(hq).put("/api/config", {"currency": "SGD"}, format="json")
    assert r.status_code == 200 and r.json()["symbol"] == "S$"
    assert api(hq).put("/api/config", {"currency": "USD"}, format="json").status_code == 400
    assert AuditLog.objects.filter(action="settings.currency").exists()


def test_invoice_keeps_its_currency_after_switch(api, hq, frontdesk, tess, jb, svc):
    from sales import services as sales
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                               lines=[{"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 1,
                                       "unit_price": svc["EY-002"].normal_price, "credits": []}])
    assert inv.currency == "MYR"
    api(hq).put("/api/config", {"currency": "SGD"}, format="json")
    inv.refresh_from_db()
    assert inv.currency == "MYR"


# ---------------- Staff notifications ----------------
def _book(by, tess, jb, therapist, svc, day=2, hh=11):
    return bk.create_booking(client=tess.client, outlet=jb, therapist=therapist.staff_profile, start=at(day, hh),
                             items=[{"service_id": svc["EY-002"].pk}], by=by)


def test_new_staff_booking_notifies_beautician_and_outlet_desk(frontdesk, manager, tess, jb, cindy, svc):
    a = _book(frontdesk, tess, jb, cindy, svc)
    to = set(Notification.objects.filter(kind="booking_new", data__appointment=a.pk).values_list("user__phone", flat=True))
    assert cindy.phone in to and manager.phone in to
    assert frontdesk.phone not in to          # the person who made it is not told about it


def test_app_booking_announced_to_staff_once_paid(pay_at_booking, tess, jb, cindy, svc):
    a = _book(tess, tess, jb, cindy, svc)
    assert not Notification.objects.filter(kind="booking_new", data__appointment=a.pk).exists()
    bk.pay_booking(a, tess)
    assert Notification.objects.filter(kind="booking_new", data__appointment=a.pk, user=cindy).exists()


def test_cancel_and_move_notify_staff(frontdesk, manager, tess, jb, cindy, svc):
    from core.crypto import decrypt
    from core import pins
    a = _book(frontdesk, tess, jb, cindy, svc, day=3)
    pin = decrypt(pins.ensure_pin(jb).pin_encrypted)
    bk.reschedule(a, frontdesk, at(3, 14), pin=pin)
    assert Notification.objects.filter(kind="booking_changed", user=cindy, data__appointment=a.pk).exists()
    bk.cancel_booking(a, frontdesk, "Client asked", pin=pin)
    assert Notification.objects.filter(kind="booking_cancelled", user=cindy, data__appointment=a.pk).exists()


def test_upcoming_reminder_sent_once(frontdesk, tess, jb, cindy, svc):
    a = _book(frontdesk, tess, jb, cindy, svc)
    Appointment.objects.filter(pk=a.pk).update(status=Appointment.Status.CONFIRMED,
                                               start=timezone.now() + timedelta(minutes=40),
                                               end=timezone.now() + timedelta(minutes=100))
    assert bk.remind_staff_upcoming() >= 1
    assert bk.remind_staff_upcoming() == 0
    n = Notification.objects.get(kind="booking_upcoming", data__appointment=a.pk)
    assert n.user == cindy and "min" in n.title


def test_upcoming_endpoint_scoped(api, frontdesk, tess, jb, cindy, wendy, svc):
    a = _book(frontdesk, tess, jb, cindy, svc, day=1, hh=16)
    Appointment.objects.filter(pk=a.pk).update(start=timezone.now() + timedelta(hours=2),
                                               end=timezone.now() + timedelta(hours=3))
    ids = [x["id"] for x in api(cindy).get("/api/appointments/upcoming").json()]
    assert a.pk in ids
    assert a.pk not in [x["id"] for x in api(wendy).get("/api/appointments/upcoming").json()]
    assert api(tess).get("/api/appointments/upcoming").status_code == 403


# ---------------- Transactions ----------------
def _paid_sale(frontdesk, tess, jb, svc, price):
    from sales import services as sales
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                               lines=[{"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 1,
                                       "unit_price": price, "credits": []}])
    sales.mark_paid(inv, "CARD", inv.total, "", by=frontdesk)
    return inv


def test_transactions_list_totals_refunds_and_scope(api, hq, accounts, frontdesk, cindy, tess, jb, svc):
    from sales import services as sales
    inv = _paid_sale(frontdesk, tess, jb, svc, svc["EY-002"].normal_price)
    line = inv.lines.first()
    sales.refund(inv, hq, lines=[{"line_id": line.pk, "amount": line.amount}], method="WALLET", reason="Test")
    r = api(hq).get("/api/transactions", {"q": inv.code}).json()
    kinds = sorted(x["kind"] for x in r["results"])
    assert kinds == ["PAYMENT", "REFUND"]
    assert D(r["totals"]["net"]) == 0
    assert api(accounts).get("/api/transactions").status_code == 200
    assert api(cindy).get("/api/transactions").status_code == 403          # plain beautician: no
    other = user("+60120000011")                                          # KL manager: not JB's sales
    assert inv.code not in [x["invoice_code"] for x in api(other).get("/api/transactions").json()["results"]]
    mine = api(tess).get("/api/me/transactions").json()["results"]
    assert inv.code in [x["invoice_code"] for x in mine]


def test_transactions_sales_vs_collection(api, hq, frontdesk, tess, jb, svc):
    """Total sales = invoices (paid or not); collection leaves out wallet / deposit balances; outstanding = unpaid."""
    from sales import services as sales
    from sales.models import Invoice, Payment
    p = svc["EY-002"].normal_price
    _paid_sale(frontdesk, tess, jb, svc, p)                                         # card
    unpaid = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk, lines=[
        {"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 2, "unit_price": p, "credits": []}])
    Invoice.objects.filter(pk=unpaid.pk).update(status=Invoice.Status.UNPAID, paid_amount=p / 2)
    Payment.objects.create(invoice=unpaid, method="CASH", amount=p / 2)              # part paid in cash
    wal = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk, lines=[
        {"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 1, "unit_price": p, "credits": []}])
    Invoice.objects.filter(pk=wal.pk).update(status=Invoice.Status.PAID, paid_amount=p)
    Payment.objects.create(invoice=wal, method="WALLET", amount=p)                  # from an existing wallet balance
    t = api(hq).get("/api/transactions", {"outlet": jb.pk}).json()["totals"]
    assert D(t["total_sales"]) == p * 4
    assert D(t["collection"]) == p + p / 2 and D(t["from_balances"]) == p
    assert D(t["outstanding"]) == p * 2 - p / 2
    assert D(t["net_collection"]) == D(t["collection"]) - D(t["refunds"])


def test_transactions_csv_export_is_logged(api, hq, frontdesk, tess, jb, svc):
    _paid_sale(frontdesk, tess, jb, svc, svc["EY-002"].normal_price)
    r = api(hq).get("/api/transactions", {"export": "csv"})
    body = b"".join(r.streaming_content).decode()
    assert "Invoice" in body and "Payment" in body
    assert AuditLog.objects.filter(action="transactions.export").exists()


# ---------------- Leave & roster ----------------
def _lt(code):
    from workforce.models import LeaveType
    return LeaveType.objects.get(code=code)


def test_manager_records_and_approves_leave_for_own_staff_only(api, manager, cindy):
    d = (timezone.localdate() + timedelta(days=10)).isoformat()
    r = api(manager).post("/api/leave", {"staff": cindy.staff_profile.pk, "leave_type": _lt("AL").pk,
                                         "starts": d, "ends": d, "approve": True}, format="json")
    assert r.status_code == 201 and r.json()["status"] == "APPROVED"
    kl_staff = user("+60120000023")   # Priya, KL
    r = api(manager).post("/api/leave", {"staff": kl_staff.staff_profile.pk, "leave_type": _lt("AL").pk,
                                         "starts": d, "ends": d}, format="json")
    assert r.status_code == 403


def test_manager_cancels_approved_leave_and_frees_roster(api, manager, cindy):
    from people.models import Shift
    d = timezone.localdate() + timedelta(days=11)
    r = api(manager).post("/api/leave", {"staff": cindy.staff_profile.pk, "leave_type": _lt("AL").pk,
                                         "starts": d.isoformat(), "ends": d.isoformat(), "approve": True}, format="json")
    assert Shift.objects.filter(staff=cindy.staff_profile, date=d, kind=Shift.Kind.LEAVE).exists()
    r = api(manager).post(f"/api/leave/{r.json()['id']}/cancel", {"reason": "Changed plans"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert not Shift.objects.filter(staff=cindy.staff_profile, date=d, kind=Shift.Kind.LEAVE).exists()


def test_team_balances_scoped_and_entitlements_hq_only(api, manager, hq, cindy):
    names = [x["name"] for x in api(manager).get("/api/leave/team").json()]
    assert cindy.name in names and "Priya R." not in " ".join(names)
    body = {"staff": cindy.staff_profile.pk, "leave_type": _lt("AL").pk, "days": 16}
    assert api(manager).put("/api/leave/entitlement", body, format="json").status_code == 403
    r = api(hq).put("/api/leave/entitlement", body, format="json")
    assert r.status_code == 200 and any(b["code"] == "AL" and D(str(b["entitled"])) >= 16 for b in r.json())


def test_staff_cannot_delete_roster_shift_but_manager_can(api, manager, cindy):
    from people.models import Shift
    s = Shift.objects.filter(staff=cindy.staff_profile).first()
    assert api(cindy).delete(f"/api/shifts/{s.pk}").status_code == 403
    assert api(manager).delete(f"/api/shifts/{s.pk}").status_code == 204


def test_manager_edits_own_outlet_details_only(api, manager, hq, jb):
    from core.models import Outlet
    own = Outlet.objects.get(pk=manager.outlet_id)
    other = Outlet.objects.exclude(pk=own.pk).first()
    assert api(manager).patch(f"/api/outlets/{own.pk}", {"phone": "+6071111111"}, format="json").status_code == 200
    assert api(manager).put(f"/api/outlets/{own.pk}/hours", [{"weekday": 6, "is_open": False}], format="json").status_code == 200
    for field, value in (("code", "ZZ"), ("geofence_m", 5000), ("visible_in_app", False), ("is_active", False)):
        assert api(manager).patch(f"/api/outlets/{own.pk}", {field: value}, format="json").status_code == 403, field
    assert api(manager).patch(f"/api/outlets/{other.pk}", {"phone": "1"}, format="json").status_code in (403, 404)
    assert api(manager).post("/api/outlets", {"code": "NEW", "name": "x", "address": "y"}, format="json").status_code == 403
    assert api(hq).patch(f"/api/outlets/{jb.pk}", {"phone": "+6071234567"}, format="json").status_code == 200


# ---------------- Full audit trail ----------------
def test_every_write_is_logged_with_secrets_hidden(api, manager, cindy):
    before = AuditLog.objects.count()
    d = (timezone.localdate() + timedelta(days=12)).isoformat()
    api(manager).post("/api/leave", {"staff": cindy.staff_profile.pk, "leave_type": _lt("AL").pk,
                                     "starts": d, "ends": d, "pin": "1234"}, format="json")
    e = AuditLog.objects.filter(action="request.create", entity="leave").latest("id")
    assert e.actor == manager and e.after["data"]["pin"] == "[hidden]" and e.after["status"] == 201
    assert AuditLog.objects.count() >= before + 2   # request entry + business event


def test_refused_attempts_and_sign_ins_are_logged(api, accounts):
    api(accounts).get("/api/payroll/salaries")
    assert AuditLog.objects.filter(action="request.view.denied", actor=accounts, entity__startswith="payroll").exists()
    api().post("/api/auth/otp/verify", {"phone": accounts.phone, "code": "000000"}, format="json")
    e = AuditLog.objects.filter(action="auth.login.failed").latest("id")
    assert e.actor == accounts and "code" not in (e.after or {})


def test_payroll_entries_hidden_from_hq_audit_view(api, owner, hq):
    api(owner).get("/api/payroll/salaries")
    owner_view = [e["entity"] for e in api(owner).get("/api/audit", {"q": "payroll"}).json()["results"]]
    hq_view = [e["entity"] for e in api(hq).get("/api/audit", {"q": "payroll"}).json()["results"]]
    assert any(x.startswith("payroll") for x in owner_view)
    assert not any(x.startswith("payroll") for x in hq_view)


def test_audit_chain_verifies_and_exports(api, hq):
    r = api(hq).get("/api/audit/verify").json()
    assert r["ok"] is True
    csv = b"".join(api(hq).get("/api/audit", {"export": "csv"}).streaming_content).decode()
    assert "Action" in csv


def test_manager_copies_roster_week_for_own_outlet_only(api, manager, jb):
    from datetime import date as d
    from people.models import Shift
    today = timezone.localdate()
    mon = today - timedelta(days=today.weekday())
    r = api(manager).post("/api/shifts/copy-week", {"outlet": jb.pk, "from": mon.isoformat(),
                                                    "to": (mon + timedelta(days=21)).isoformat()}, format="json")
    assert r.status_code == 200 and r.json()["created"] > 0
    kl = user("+60120000011").outlet
    r = api(manager).post("/api/shifts/copy-week", {"outlet": kl.pk, "from": mon.isoformat(),
                                                    "to": (mon + timedelta(days=21)).isoformat()}, format="json")
    assert r.status_code == 403


# ---------------- Leave types & per-staff entitlements ----------------
def test_medical_and_unpaid_leave_exist_as_standard_types():
    from workforce.models import LeaveType
    mc, ul = LeaveType.objects.get(code="MC"), LeaveType.objects.get(code="UL")
    assert mc.paid and mc.needs_document and mc.prorates_commission
    assert not ul.paid and ul.prorates_commission


def test_hq_sets_different_entitlements_per_staff_on_profile(api, hq, manager, cindy, wendy):
    al = _lt("AL").pk
    r = api(hq).patch(f"/api/users/{cindy.pk}", {"leave_entitlements": [{"leave_type": al, "days": 18}]}, format="json")
    assert r.status_code == 200
    api(hq).patch(f"/api/users/{wendy.pk}", {"leave_entitlements": [{"leave_type": al, "days": 10}]}, format="json")
    get = lambda u: next(b for b in api(hq).get("/api/leave/entitlement", {"staff": u.staff_profile.pk}).json() if b["code"] == "AL")
    assert D(str(get(cindy)["days"])) == 18 and D(str(get(wendy)["days"])) == 10
    assert api(manager).put("/api/leave/entitlement", {"staff": cindy.staff_profile.pk, "items": [{"leave_type": al, "days": 30}]},
                            format="json").status_code == 403
    assert AuditLog.objects.filter(action="leave.entitlement", after__changes__AL__to="18.0").exists() or \
        AuditLog.objects.filter(action="leave.entitlement").exists()


def test_new_staff_get_default_entitlements(api, hq, jb):
    r = api(hq).post("/api/users", {"name": "New Girl", "phone": "+60129990001", "role": "STAFF", "outlet": jb.pk,
                                    "password": "Seduisant#2026",
                                    "leave_entitlements": [{"leave_type": _lt("AL").pk, "days": 8}]}, format="json")
    assert r.status_code == 201
    bal = {b["code"]: b for b in api(hq).get("/api/leave/entitlement", {"staff": r.json()["staff_id"]}).json()}
    assert D(str(bal["AL"]["days"])) == 8 and D(str(bal["MC"]["days"])) == 14 and bal["UL"]["entitled"] is None


def test_paid_leave_limited_by_balance_unpaid_is_not(api, hq, cindy):
    api(hq).put("/api/leave/entitlement", {"staff": cindy.staff_profile.pk,
                                           "items": [{"leave_type": _lt("AL").pk, "days": 1}]}, format="json")
    mon = timezone.localdate() + timedelta(days=(7 - timezone.localdate().weekday()) + 28)
    body = {"leave_type": _lt("AL").pk, "starts": mon.isoformat(), "ends": (mon + timedelta(days=1)).isoformat()}
    r = api(cindy).post("/api/leave", body, format="json")
    assert r.status_code == 400 and r.json()["code"] == "not_enough_leave" and "Unpaid" in r.json()["detail"]
    body["leave_type"] = _lt("UL").pk
    assert api(cindy).post("/api/leave", body, format="json").status_code == 201


def test_entitlements_roll_over_to_new_year():
    from workforce import services as wf
    from workforce.models import LeaveEntitlement
    year = timezone.localdate().year + 1
    wf.roll_over_entitlements(year)
    cindy = user("+60120000020")
    assert LeaveEntitlement.objects.filter(staff=cindy.staff_profile, year=year, leave_type__code="AL").exists()


# ---------------- Staff bookings: logged in detail, HQ notified ----------------
def test_staff_booking_logged_with_details_and_hq_notified(frontdesk, hq, tess, jb, cindy, svc):
    a = _book(frontdesk, tess, jb, cindy, svc, day=4)
    e = AuditLog.objects.get(action="booking.create_by_staff", entity_id=str(a.pk))
    assert e.actor == frontdesk and "Tess" in e.after["client"] and e.after["beautician"] == cindy.name
    assert "Front" in e.after["booked_by"]
    assert Notification.objects.filter(user=hq, kind="booking_by_staff", data__appointment=a.pk).exists()


def test_client_app_booking_does_not_alert_hq(pay_at_booking, hq, tess, jb, cindy, svc):
    a = _book(tess, tess, jb, cindy, svc, day=5)
    assert not Notification.objects.filter(user=hq, kind="booking_by_staff", data__appointment=a.pk).exists()
    assert AuditLog.objects.filter(action="booking.create", entity_id=str(a.pk)).exists()


# ---------------- Regression tests from the platform audit ----------------
def test_missing_or_bad_query_params_give_400_not_500(api, hq, cindy):
    assert api(hq).get("/api/availability").status_code == 400
    assert api(hq).get("/api/availability", {"outlet": 1, "service": 1, "date": "nope"}).status_code == 400
    assert api(hq).get("/api/reports/sales").status_code == 200            # defaults to this month
    assert api(cindy).get("/api/commission/statements/mine").status_code == 200
    assert api(hq).get("/api/attendance/kiosk").status_code == 400         # HQ has no outlet of its own


def test_desk_records_payment_without_online_gateway(api, frontdesk, tess, jb, cindy, svc, monkeypatch):
    from sales import payments
    called = []
    monkeypatch.setattr(payments, "provider", lambda: called.append(1) or (_ for _ in ()).throw(AssertionError))
    a = _book(frontdesk, tess, jb, cindy, svc, day=6)
    r = api(frontdesk).post(f"/api/appointments/{a.pk}/pay", {"method": "CASH"}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "CONFIRMED" and not called
    assert api(frontdesk).post(f"/api/appointments/{a.pk}/pay", {"method": "BITCOIN"}, format="json").status_code == 400


def test_approving_leave_over_bookings_flags_them_for_a_standin(api, manager, hq, frontdesk, tess, jb, cindy, svc):
    a = _book(frontdesk, tess, jb, cindy, svc, day=8)
    d = timezone.localtime(a.start).date().isoformat()
    r = api(cindy).post("/api/leave", {"leave_type": _lt("UL").pk, "starts": d, "ends": d}, format="json")
    assert [c["id"] for c in r.json()["clashes"]] == [a.pk]          # visible before approving
    r = api(manager).post(f"/api/leave/{r.json()['id']}/decide", {"approve": True}, format="json")
    assert r.status_code == 200
    a.refresh_from_db()
    assert a.standin_requested
    assert Notification.objects.filter(user=hq, kind="standin_needed", data__appointment=a.pk).exists()
    assert AuditLog.objects.filter(action="leave.approve", outlet=jb).exists()   # visible in the manager's audit


def test_colleagues_do_not_see_commission_setup(api, cindy, hq):
    row = api(cindy).get("/api/staff").json()["results"][0]
    assert "tl_override_rate" not in row and "commission_group" not in row
    assert "tl_override_rate" in api(hq).get("/api/staff").json()["results"][0]


def test_salary_change_logged_with_old_and_new_amount(api, owner, cindy):
    from compensation.models import SalaryProfile
    s = SalaryProfile.objects.filter(staff=cindy.staff_profile).first()
    api(owner).patch(f"/api/payroll/salaries/{s.pk}", {"basic_salary": "2600.00"}, format="json")
    e = AuditLog.objects.filter(action="salary.change").latest("id")
    assert e.before["basic_salary"] != e.after["basic_salary"] and e.after["basic_salary"] == "2600.00"


def test_pos_package_sale_needs_a_client(api, frontdesk, jb):
    from catalog.models import Package
    pkg = Package.objects.first()
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1,
                                                                         "unit_price": str(pkg.normal_price), "credits": []}]}, format="json")
    assert r.status_code == 400 and r.json()["code"] == "client_required"


def test_dashboard_sales_today_is_net_of_refunds(api, hq, frontdesk, tess, jb, svc):
    from sales import services as sales
    before = D(str(api(hq).get("/api/dashboard").json()["sales_today"]))
    inv = _paid_sale(frontdesk, tess, jb, svc, svc["EY-002"].normal_price)
    line = inv.lines.first()
    sales.refund(inv, hq, lines=[{"line_id": line.pk, "amount": line.amount}], method="WALLET", reason="x")
    from django.core.cache import cache
    cache.clear()
    assert D(str(api(hq).get("/api/dashboard").json()["sales_today"])) == before


def test_createsuperuser_makes_a_working_owner(api):
    from core.models import Role, User
    u = User.objects.create_superuser("+60129990009", "Str0ng#Pass", name="Real Owner")
    assert u.role == Role.OWNER and u.staff_profile
    for path in ("/api/me", "/api/extra-hours/balance", "/api/leave/balances", "/api/payroll/salaries", "/api/dashboard"):
        assert api(u).get(path).status_code == 200, path


def test_cross_site_preflight_allows_device_header(client, settings):
    """The admin site and client app live on other domains (Render): browsers preflight every API call."""
    r = client.options("/api/auth/otp/request", HTTP_ORIGIN="https://seduisant-admin.onrender.com",
                       HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
                       HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-type,x-device-id,authorization")
    assert r.status_code == 200
    assert r["access-control-allow-origin"] == "https://seduisant-admin.onrender.com"
    assert "x-device-id" in r["access-control-allow-headers"].lower()
    r = client.options("/api/auth/otp/request", HTTP_ORIGIN="https://evil.example.com",
                       HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST")
    assert "access-control-allow-origin" not in r


def test_cors_origin_typos_are_tolerated():
    from config.settings import _origin
    assert _origin(" https://seduisant-admin.onrender.com/ ") == "https://seduisant-admin.onrender.com"
    assert _origin("seduisant-app.onrender.com") == "https://seduisant-app.onrender.com"


def test_console_sign_in_never_creates_accounts(api):
    from core.models import OtpCode, User
    phone = "+60129990077"
    r = api().post("/api/auth/otp/request", {"phone": phone}, format="json")
    code = r.json().get("dev_code")
    if code is None:
        pytest.skip("OTP echo off")
    r = api().post("/api/auth/otp/verify", {"phone": phone, "code": code, "password": "x", "console": True}, format="json")
    assert r.status_code == 403 and r.json()["code"] == "no_staff_account"
    assert not User.objects.filter(phone=phone).exists()


def test_bootstrap_turns_an_empty_client_signup_into_the_owner(monkeypatch):
    from django.core.management import call_command
    from core.models import Role, User
    from people.models import Client
    u = User.objects.create_user("+60129990088", name="New client", role=Role.CLIENT)
    Client.objects.create(user=u, code="CTEST88")
    monkeypatch.setenv("OWNER_PHONE", "+60129990088")
    monkeypatch.setenv("OWNER_NAME", "Boss")
    monkeypatch.setenv("OWNER_PASSWORD", "Str0ng#Passw0rd")
    call_command("bootstrap")
    u.refresh_from_db()
    assert u.role == Role.OWNER and u.check_password("Str0ng#Passw0rd") and u.staff_profile and u.name == "Boss"
    assert not Client.objects.filter(user=u).exists()
