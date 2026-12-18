"""Importing the old system's Customer Creation and Product Owed reports, and the staff Excel template.

The files below are made-up but follow the exact shape of the old system's CSV exports.
"""
import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from sales import legacy

HEAD = ("Date Created,Time Created,Outlet,Salutation,Customer,Membership #,Membership Type,External Code,Created By,"
        "Consultant,Contact #1,Contact #2,Identification #,Passport #,Email,First Visit,Address,Country,State,City,"
        "Postcode,Source,Occupation,Marital Status,Date of Birth,Age,Race,Nationality,Religion,Customer Notes,Smoker,"
        "Drug Allergies,Current Illness / Medical Condition,Last Appointment Date,Last Appointment Time,"
        "Last Appointment Location,Next Appointment Date,Next Appointment Time,Next Appointment Location,Total Sales,"
        "Period Sales,Total Payment,Period Payment,Owing")


def cust_row(date, code_name, member, consultant, phone, sales, paid, owing):
    return (f'{date},05:02 PM,(ZZ) SEDUISANT TEST SDN BHD,MS,{code_name},{member},NO MEMBERSHIP,-,{consultant},'
            f'{consultant},{phone},-,900101015555,-,-,{date},-,MALAYSIA,-,-,-,FACEBOOK,-,SINGLE,19/10/1985,'
            f'41 Years,CHINESE,MY,BUDDHIST,-,No,-,-,-,-,-,-,-,-,{sales},{sales},{paid},{paid},"{owing} (8.47%)"')


CUSTOMERS = "\n".join([
    "\ufeffCustomer Creation", "Report from beginning", "", "Total Customers", "3", "", HEAD,
    cust_row("17/12/2026", "ZZS017 SING AI YEN", "SZZ001", "TEST CONSULTANT ZZ", "+60125250001", "156.00", "156.00", "0.00"),
    cust_row("01/01/2026", "ZZA001 ANG SU YEE", "SZZ002", "TEST CONSULTANT ZZ", "+60125250002", "1000.00", "900.00", "100.00"),
    cust_row("02/01/2026", "ZZB002 BEE LIM", "SZZ003", "-", "+60125250002", "50.00", "50.00", "0.00"),
    'Total,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,,"1,206.00",,"1,106.00",,100.00',
]).encode()

OWED = "\n".join([
    "\ufeffProduct Owed to Customer", "Report from beginning", "",
    "Total Products Owed Qty,Total Products Owed,Total Customer Owing,Total Expired Owing,Average Owing",
    "3.00,454.00,10.00,0.00,1", "",
    "Trans #,SO Date,SO Time,Outlet,Product,Owed Products Qty,Owing Value,Customer Owing,Expired Owing,Status",
    "ZZA001 ANG SU YEE (SZZ002) · Contact #1: +60125250002 · Contact #2: - · Identification #: 1 · Country: MALAYSIA,,,,,,,,,",
    "SO/1/1,09/12/2026,19:43:47,(ZZ) SEDUISANT TEST SDN BHD,(ZT-001) - ZZ TEST SERUM 30ML,2,300.00,10.00,-,Active",
    "Total,,,,,2.00,300.00,10.00,0.00,",
    "ZZN009 NEW PERSON (SZZ009) · Contact #1: +60125250009 · Contact #2: - · Country: MALAYSIA,,,,,,,,,",
    "SO/1/2,24/04/2026,16:35:40,(ZZ) SEDUISANT TEST SDN BHD,(ZT-002) - ZZ MASK,1,154.00,0.00,-,Active",
    "Total,,,,,1.00,154.00,0.00,0.00,",
    "Grand Total,,,,,3.00,454.00,10.00,0.00,",
]).encode()


@pytest.fixture
def imported(db, owner):
    a = legacy.run("customers", CUSTOMERS, owner, dry_run=False, filename="c.csv")
    b = legacy.run("products_owed", OWED, owner, dry_run=False, filename="o.csv")
    return a, b


def test_detects_file_types():
    assert legacy.detect("x.csv", CUSTOMERS) == "customers"
    assert legacy.detect("x.csv", OWED) == "products_owed"
    assert legacy.detect("Staff.xlsx", b"") == "staff"
    assert legacy.detect("x.csv", b"hello") is None


def test_dry_run_keeps_nothing(db, owner):
    from people.models import Client
    r = legacy.run("customers", CUSTOMERS, owner, dry_run=True)
    assert r["created"] == 3 and r["dry_run"]
    assert not Client.objects.filter(code__startswith="ZZ").exists()


def test_customers_and_owed_products(imported):
    from people.models import Client
    from sales.models import ProductOwed
    a, b = imported
    assert a["created"] == 3 and a["summary"]["shared_phone_numbers"] == 1
    ang = Client.objects.get(code="ZZA001")
    assert ang.user.name == "Ang Su Yee" and ang.outstanding == Decimal("100.00")
    assert ang.legacy_consultant == "TEST CONSULTANT ZZ" and ang.membership_no == "SZZ002"
    # older client keeps the shared login; the newer one keeps the number as contact only
    bee = Client.objects.get(code="ZZB002")
    assert ang.user.phone == "+60125250002" and bee.user.phone.startswith("~") and bee.contact_phone == "+60125250002"
    # IC, race and religion are never stored
    assert "900101015555" not in str(Client.objects.filter(code="ZZA001").values().first())
    assert b["summary"]["matches_report_grand_total"] is True and b["created"] == 2
    owed = ProductOwed.objects.get(client=ang)
    assert owed.quantity == 2 and owed.product.sku == "ZT-001" and owed.outlet.code == "ZZ"
    assert Client.objects.get(code="ZZN009").home_outlet.code == "ZZ"   # only in the owed report: created, with its outlet


def test_reimport_is_idempotent(imported, owner):
    from sales.models import ProductOwed
    a = legacy.run("customers", CUSTOMERS, owner, dry_run=False)
    b = legacy.run("products_owed", OWED, owner, dry_run=False)
    assert a["created"] == 0 and a["updated"] == 3 and b["created"] == 2
    assert ProductOwed.objects.filter(client__code__startswith="ZZ").count() == 2


def test_collect_owed_product(imported, api, owner):
    from sales.models import ProductOwed
    o = ProductOwed.objects.get(client__code="ZZA001")
    c = api(owner)
    assert c.post(f"/api/products-owed/{o.id}/collect", {"quantity": 3}, format="json").status_code == 400
    r = c.post(f"/api/products-owed/{o.id}/collect", {"quantity": 1}, format="json")
    assert r.status_code == 200 and r.data["quantity"] == 1 and r.data["collected"] == 1
    r = c.post(f"/api/products-owed/{o.id}/collect", {"quantity": 1}, format="json")
    assert r.data["status"] == "COLLECTED"
    detail = c.get(f"/api/clients/{o.client_id}").data
    assert detail["products_owed"] == [] and detail["outstanding"] == "100.00"
    # re-importing after collections have started is refused, so nothing is handed over twice
    with pytest.raises(ValueError):
        legacy.run("products_owed", OWED, owner, dry_run=True)


def _post(api_client, data, capture):
    with capture(execute=True):
        r = api_client.post("/api/imports", data, format="multipart")
    if r.status_code == 202:
        r = api_client.get(f"/api/imports/{r.data['id']}")
        assert r.data["status"] in ("DONE", "FAILED"), r.data
    return r


def test_import_endpoint_is_hq_only(db, api, owner, frontdesk, django_capture_on_commit_callbacks):
    f = io.BytesIO(CUSTOMERS)
    f.name = "customers.csv"
    assert api(frontdesk).post("/api/imports", {"file": f}, format="multipart").status_code == 403
    f.seek(0)
    r = _post(api(owner), {"file": f}, django_capture_on_commit_callbacks)
    assert r.data["status"] == "DONE" and r.data["result"]["reports"][0]["kind"] == "customers" and r.data["dry_run"] is True
    from sales.models import ImportJob
    assert ImportJob.objects.get(pk=r.data["id"]).files == []        # uploaded contents not kept


def test_staff_template_round_trip(imported, api, owner, hq):
    from people.models import Client, StaffProfile
    resp = api(owner).get("/api/imports/staff-template")
    wb = load_workbook(io.BytesIO(resp.content))
    ws = wb["Staff"]
    assert ws["I3"].value == "TEST CONSULTANT ZZ"
    ws["A3"], ws["B3"], ws["C3"], ws["E3"], ws["F3"], ws["H3"], ws["O3"], ws["Q3"] = (
        "ZZ-01", "Test Consultant", "016-555 0101", "Beautician / Staff", "ZZ", "Yes", 2500, 16)
    ws["A4"], ws["B4"], ws["C4"], ws["E4"] = "ZZ-02", "No Role", "016-555 0102", "Wizard"
    buf = io.BytesIO()
    wb.save(buf)
    raw = buf.getvalue()
    # HQ can import staff but never salaries
    r = legacy.run("staff", raw, hq, dry_run=True)
    assert r["created"] == 1 and r["skipped"] == 1 and r["passwords"] == []
    assert any("Owner" in n for n in r["notes"])
    r = legacy.run("staff", raw, owner, dry_run=False)
    sp = StaffProfile.objects.get(user__staff_code="ZZ-01")
    assert sp.salary.basic_salary == 2500 and r["passwords"][0]["phone"] == "+60165550101"
    assert Client.objects.filter(code="ZZA001", consultant=sp).exists()
    assert r["summary"]["clients_linked_to_consultant"] == 2


SERVICES = "\n".join([
    "\ufeffService Listing by Outlet", '"Report from Friday"', "",
    "Service,Type,Category,SKU,Duration,Incentive Type,Incentive Payout,Cash Price,Tax Rate (%),Tax Amount,BP Price,"
    "Loyalty Points Price,Discount Capping (%),M&M Tied,Consumables Tied",
    "(ZS) SEDUISANT TEST SDN.BHD (000000-K),,,,,,,,,,,,,,",
    "ZZ MESO,S(R),ZFACIAL,ZFC-034,1 Hour(s) 30 Minute(s),Positions,STANDARD (Female 2.50%) (Male 2.50%); OFFICE (Female MYR 0.00) (Male MYR 0.00),128 - 388,0.00,0.00,0.00,0.00,-1.00,,",
    "ZZ MESO,FOC,ZFACIAL,ZFC-034-F,1 Hour(s) 30 Minute(s),Positions,STANDARD (Female MYR 2.00) (Male MYR 2.00); OFFICE (Female MYR 0.00) (Male MYR 0.00),0.00,0.00,0.00,0.00,0.00,0.00,-1.00,,",
    '"TRIAL- \nZZ LEG",S(R),TRIAL,ZT-044,0 Hour(s) 30 Minute(s),Positions,STANDARD (Female MYR 5.00) (Male MYR 5.00); OFFICE (Female MYR 0.00) (Male MYR 0.00),"1,148.00",0.00,0.00,0.00,0.00,0.00,,',
    "ZZ SCRUB,S(R),TOP UP,ZFC-034,0 Hour(s) 20 Minute(s),Positions,STANDARD (Female MYR 0.00) (Male MYR 0.00); OFFICE (Female MYR 0.00) (Male MYR 0.00),28 - 98,0.00,0.00,0.00,0.00,-1.00,,",
]).encode()


def test_service_menu_import(db, owner):
    from catalog.models import Service
    assert legacy.detect("s.csv", SERVICES) == "services"
    r = legacy.run("services", SERVICES, owner, dry_run=False)
    assert r["created"] == 4 and r["summary"]["free_of_charge_copies"] == 1 and r["summary"]["outlets"] == "ZS"
    meso = Service.objects.get(sku="ZFC-034")
    assert (meso.min_price, meso.max_price, meso.normal_price, meso.duration_min) == (128, 388, 128, 90)
    assert meso.outlets.filter(code="ZS").exists() and meso.is_active
    foc = Service.objects.get(sku="ZFC-034-F")
    assert not foc.is_active and foc.service_points == 2 and foc.name.endswith("(FOC)")
    trial = Service.objects.get(sku="ZT-044")
    assert trial.name == "TRIAL- ZZ LEG" and trial.one_per_client and trial.normal_price == 1148
    assert Service.objects.get(sku="ZFC-034-2").name == "ZZ SCRUB"  # reused SKU kept, not overwritten
    foc.is_active = True
    foc.save()
    r = legacy.run("services", SERVICES, owner, dry_run=False)
    assert r["updated"] == 4 and Service.objects.get(sku="ZFC-034-F").is_active  # switch kept on re-import


SVC_OWED = "\n".join([
    "\ufeffService Value Owed to Customer", "Report from beginning", "",
    "Total Services Owed Qty,Total Services Owed,Total Customer Owing,Total Expired Owing,Average Owing",
    '9,"1,300.00",500.00,0.00,1', "",
    "Trans #,SO Date,SO Time,Outlet,Service,Promo,Owed Services Qty,Owing Value,Customer Owing,Expired Owing,Status",
    "ZZA001 ANG SU YEE (SZZ002) · Contact #1: +60125250002 · Contact #2: - · Country: MALAYSIA,,,,,,,,,,",
    'SO/1/9,19/08/2026,15:24:51,(ZZ) SEDUISANT TEST SDN BHD,(ZFC-034) - ZZ MESO,PROMO *10,8,"1,200.00",0.00,-,Active',
    "Total,,,,,,8,\"1,200.00\",0.00,0.00,",
    "(ZRU032) THOY SOK YEE (ZRUS1) · Contact #1: +60125250077 · Contact #2: - · Country: MALAYSIA,,,,,,,,,,",
    "SO/1/10,23/05/2026,20:20:57,(ZZ) SEDUISANT TEST SDN BHD,(ZFC-034) - ZZ MESO,-,0,32.00,500.00,-,Active",
    "SO/1/10,23/05/2026,20:20:57,(ZZ) SEDUISANT TEST SDN BHD,(ZNEW-1) - ZZ NOT ON MENU,-,1,68.00,0.00,-,Active",
    "Total,,,,,,1,100.00,500.00,0.00,",
    'Grand Total,,,,,,9,"1,300.00",500.00,0.00,',
]).encode()


def test_treatment_sessions_owed(imported, owner, api, frontdesk):
    from people.models import Client, PackageBalance
    legacy.run("services", SERVICES, owner, dry_run=False)
    assert legacy.detect("x.csv", SVC_OWED) == "services_owed"
    r = legacy.run("services_owed", SVC_OWED, owner, dry_run=False)
    assert r["created"] == 3 and r["summary"]["matches_report_grand_total"] is True
    ang = PackageBalance.objects.get(client__code="ZZA001")
    assert ang.sessions_left == 8 and ang.value == 1200 and ang.note == "PROMO *10"
    assert ang.service.outlets.filter(code="ZZ").exists()        # can be redeemed where it was bought
    thoy = Client.objects.get(code="ZRU032")                       # "(ZRU032)" code in brackets understood
    locked = PackageBalance.objects.get(client=thoy, service__sku="ZFC-034")
    assert locked.sessions_left == 0 and locked.client_owing == 500
    assert PackageBalance.objects.filter(service__sku="ZNEW-1").exists()
    # re-import replaces, not duplicates
    legacy.run("services_owed", SVC_OWED, owner, dry_run=False)
    assert PackageBalance.objects.filter(source="migration", client__code__in=["ZZA001", "ZRU032"]).count() == 3
    # releasing the locked package once paid: management only, audited
    locked = PackageBalance.objects.get(client=thoy, service__sku="ZFC-034")
    url = f"/api/clients/{thoy.id}/packages/{locked.id}/adjust"
    assert api(frontdesk).post(url, {"sessions": 10, "reason": "paid"}, format="json").status_code == 403
    assert api(owner).post(url, {"sessions": 10}, format="json").status_code == 400
    res = api(owner).post(url, {"sessions": 10, "reason": "Client paid the balance"}, format="json")
    assert res.status_code == 200 and res.data["sessions_left"] == 10 and res.data["sessions_total"] == 10


def test_multi_file_upload_orders_and_is_all_or_nothing(db, api, owner, django_capture_on_commit_callbacks):
    from people.models import Client, PackageBalance
    cap = django_capture_on_commit_callbacks

    def f(raw, name):
        b = io.BytesIO(raw)
        b.name = name
        return b
    # chosen in the "wrong" order on purpose
    files = [f(SVC_OWED, "4.csv"), f(OWED, "3.csv"), f(SERVICES, "2.csv"), f(CUSTOMERS, "1.csv")]
    r = _post(api(owner), {"file": files}, cap)
    assert r.data["status"] == "DONE" and r.data["dry_run"] is True
    assert [x["label"] for x in r.data["result"]["reports"]] == ["Customer Creation", "Service Listing",
                                                                  "Product Owed to Customer", "Service Value Owed to Customer"]
    assert not Client.objects.filter(code="ZZA001").exists()      # preview saved nothing
    for x in files:
        x.seek(0)
    r = _post(api(owner), {"file": files, "dry_run": "0"}, cap)
    assert r.data["status"] == "DONE" and r.data["dry_run"] is False
    assert PackageBalance.objects.filter(client__code="ZZA001", sessions_left=8).exists()
    # a bad file stops the whole batch
    r = _post(api(owner), {"file": [f(CUSTOMERS, "1.csv"), f(b"nonsense", "x.csv")]}, cap)
    assert r.status_code == 400 and "x.csv" in str(r.data)          # rejected at upload
    r = _post(api(owner), {"file": [f(CUSTOMERS, "a.csv"), f(CUSTOMERS, "b.csv")]}, cap)
    assert r.status_code == 400 and "a.csv" in str(r.data)


def test_import_runs_even_if_queue_is_down(db, api, owner, django_capture_on_commit_callbacks, monkeypatch):
    from sales import tasks

    def boom(*a, **k):
        raise ConnectionError("no broker")

    class InlineThread:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            tasks.process(*self.args)
    monkeypatch.setattr(tasks.run_import_job, "delay", boom)
    monkeypatch.setattr(tasks.threading, "Thread", InlineThread)
    b = io.BytesIO(CUSTOMERS)
    b.name = "c.csv"
    r = _post(api(owner), {"file": b}, django_capture_on_commit_callbacks)
    assert r.data["status"] == "DONE"


def test_stalled_import_restarts_then_fails(db, api, owner, django_capture_on_commit_callbacks, monkeypatch):
    """If the process running an import dies (restart / out of memory), checking on it starts it again once."""
    import time as _t
    from datetime import timedelta
    from django.utils import timezone
    from sales import tasks
    from sales.models import ImportFile, ImportJob
    job = ImportJob.objects.create(created_by=owner, dry_run=True, filenames=["c.csv"],
                                   status=ImportJob.Status.RUNNING, started_at=timezone.now())
    ImportFile.objects.create(job=job, name="c.csv", kind="customers", data=CUSTOMERS)
    tasks.set_progress(job.pk, "Importing 1 of 1")
    assert api(owner).get(f"/api/imports/{job.pk}").data["status"] == "RUNNING"     # alive: left alone
    monkeypatch.setattr(tasks.time, "time", lambda: _t.monotonic() * 0 + 10**10)       # ...much later, silence
    j = api(owner).get(f"/api/imports/{job.pk}").data
    assert j["status"] == "DONE" and j["result"]["reports"][0]["created"] == 3              # ran again, here
    assert ImportJob.objects.get(pk=job.pk).attempts == 1
    # a second death gives up with a clear message
    job2 = ImportJob.objects.create(created_by=owner, dry_run=True, filenames=["c.csv"], attempts=1,
                                    status=ImportJob.Status.RUNNING, started_at=timezone.now() - timedelta(hours=1))
    ImportFile.objects.create(job=job2, name="c.csv", kind="customers", data=CUSTOMERS)
    j = api(owner).get(f"/api/imports/{job2.pk}").data
    assert j["status"] == "FAILED" and "two rounds" in j["error"]


def test_wrong_file_rejected_at_upload(db, api, owner):
    b = io.BytesIO(b"hello")
    b.name = "notes.csv"
    r = api(owner).post("/api/imports", {"file": b}, format="multipart")
    assert r.status_code == 400 and "notes.csv" in str(r.data)

def test_real_import_with_long_mac_filename(db, owner):
    """Mac exports put the time in the name with a look-alike colon; the audit entry must not overflow."""
    name = "18-12-2026 14\ua78949 customer_creation_report.csv"
    reps = legacy.run_many([(name, CUSTOMERS)], owner, dry_run=False)
    assert reps[0]["created"] == 3
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="import.customers", after__file=name).exists()
