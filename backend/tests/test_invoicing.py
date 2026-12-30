"""Invoices: staff create, download PDF, send to the client's app; client views and pays; all audited."""
from datetime import date, timedelta

from core.models import AuditLog


def _client(frontdesk):
    from people.models import Client
    return Client.objects.filter(home_outlet_id=frontdesk.outlet_id).select_related("user").first() or Client.objects.first()


def _service(outlet_id):
    from catalog.models import Service
    return Service.objects.filter(outlets=outlet_id, is_active=True).first()


def test_invoice_flow(db, api, frontdesk, hq, django_capture_on_commit_callbacks):
    c = _client(frontdesk)
    svc = _service(frontdesk.outlet_id)
    body = {"outlet": frontdesk.outlet_id, "client": c.id, "due_date": str(date.today() + timedelta(days=7)),
            "notes": "Package top-up & balance", "lines": [{"item_type": "SERVICE", "item_id": svc.id, "qty": 2,
                                                            "unit_price": str(svc.max_price)}]}
    r = api(frontdesk).post("/api/invoices", body, format="json")
    assert r.status_code == 201, r.data
    inv = r.data
    assert inv["status"] == "UNPAID" and inv["due_date"] and inv["notes"]
    # front desk can't add free-text charges; HQ can
    bad = api(frontdesk).post("/api/invoices", body | {"lines": [{"item_type": "CUSTOM", "description": "Old balance",
                                                                     "unit_price": "120"}]}, format="json")
    assert bad.status_code == 403
    ok = api(hq).post("/api/invoices", body | {"lines": [{"item_type": "CUSTOM", "description": "Balance from previous system",
                                                          "unit_price": "120.50"}]}, format="json")
    assert ok.status_code == 201 and ok.data["total"] == "120.50"
    # PDF
    pdf = api(frontdesk).get(f"/api/invoices/{inv['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # client can't see it until it's sent
    cl = api(c.user)
    assert inv["id"] not in [x["id"] for x in cl.get("/api/invoices").data["results"]]
    with django_capture_on_commit_callbacks(execute=True):
        s = api(frontdesk).post(f"/api/invoices/{inv['id']}/send", {}, format="json")
    assert s.status_code == 200 and s.data["sent_at"]
    from core.models import Notification
    assert Notification.objects.filter(user=c.user, kind="invoice", data__invoice=inv["id"]).exists()
    assert inv["id"] in [x["id"] for x in cl.get("/api/invoices").data["results"]]
    assert cl.get(f"/api/invoices/{inv['id']}/pdf").status_code == 200        # client downloads her own PDF
    # staff can't use the client checkout; client pays
    assert api(frontdesk).post(f"/api/invoices/{inv['id']}/checkout", {}, format="json").status_code == 403
    p = cl.post(f"/api/invoices/{inv['id']}/checkout", {"method": "FPX"}, format="json")
    assert p.status_code == 200 and p.data["status"] == "PAID" and p.data["payment_method"] == "FPX"
    assert cl.post(f"/api/invoices/{inv['id']}/checkout", {}, format="json").status_code == 400   # already paid
    for action in ("invoice.create", "invoice.pdf_download", "invoice.send", "invoice.paid"):
        assert AuditLog.objects.filter(action=action, entity_id=str(inv["id"])).exists(), action


def test_other_client_cannot_see_or_pay(db, api, frontdesk, hq):
    from people.models import Client
    c = _client(frontdesk)
    other = Client.objects.exclude(pk=c.pk).first()
    svc = _service(frontdesk.outlet_id)
    inv = api(frontdesk).post("/api/invoices", {"outlet": frontdesk.outlet_id, "client": c.id, "lines": [
        {"item_type": "SERVICE", "item_id": svc.id, "unit_price": str(svc.max_price)}]}, format="json").data
    api(frontdesk).post(f"/api/invoices/{inv['id']}/send", {}, format="json")
    o = api(other.user)
    assert o.get(f"/api/invoices/{inv['id']}/pdf").status_code == 404
    assert o.post(f"/api/invoices/{inv['id']}/checkout", {}, format="json").status_code == 404
    # cancel needs a reason and management
    assert api(frontdesk).post(f"/api/invoices/{inv['id']}/void", {"reason": "x"}, format="json").status_code == 403
    assert api(hq).post(f"/api/invoices/{inv['id']}/void", {}, format="json").status_code == 400
    v = api(hq).post(f"/api/invoices/{inv['id']}/void", {"reason": "Client changed her mind"}, format="json")
    assert v.data["status"] == "VOID" and AuditLog.objects.filter(action="invoice.void").exists()


def test_search_invoices(db, api, frontdesk, tess):
    from catalog.models import Product
    p = Product.objects.filter(is_active=True, outlets__pk=frontdesk.outlet_id).first()
    inv = api(frontdesk).post("/api/invoices", {"outlet": frontdesk.outlet_id, "client": tess.client.pk,
                                                "lines": [{"item_type": "PRODUCT", "item_id": p.pk, "qty": 1}]}, format="json").data
    for q in (inv["code"][-6:], tess.name.split()[0], tess.client.code, tess.phone[-8:]):
        r = api(frontdesk).get("/api/invoices", {"q": q}).data
        rows = r["results"] if isinstance(r, dict) else r
        assert inv["id"] in [x["id"] for x in rows], q
    r = api(frontdesk).get("/api/invoices", {"q": "zzz-no-such"}).data
    assert (r["results"] if isinstance(r, dict) else r) == []
