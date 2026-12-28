"""Every API call is recorded (reads too), can't be edited, and HQ can search and export it."""
import pytest
from django.db import connection, transaction


def test_every_call_is_recorded(api, tess, frontdesk, owner):
    from core.models import ApiRequestLog
    api(tess).get("/api/appointments")
    api(frontdesk).get("/api/clients?q=tess")
    api().get("/api/payroll/summary?year=2026&month=1")          # refused, still recorded
    api(frontdesk).post("/api/clients", {"name": "Lee Mei", "phone": "0129998877"}, format="json")
    rows = list(ApiRequestLog.objects.order_by("id").values("user_id", "method", "path", "status", "query"))
    assert {"user_id": tess.pk, "method": "GET", "path": "/api/appointments", "status": 200, "query": None} in rows
    assert any(r["path"] == "/api/clients" and r["method"] == "GET" and r["query"] == {"q": "tess"} for r in rows)
    assert any(r["path"] == "/api/payroll/summary" and r["user_id"] is None and r["status"] == 401 for r in rows)
    assert any(r["path"] == "/api/clients" and r["method"] == "POST" and r["status"] == 201 for r in rows)


def test_secrets_never_logged(api, db):
    from core.models import ApiRequestLog
    api().get("/api/clients?token=abc123&q=x")
    q = ApiRequestLog.objects.latest("id").query
    assert q["token"] == "[hidden]" and q["q"] == "x"


def test_log_cannot_be_edited_or_deleted(api, tess):
    from core.models import ApiRequestLog
    api(tess).get("/api/appointments")
    row = ApiRequestLog.objects.latest("id")
    with pytest.raises(Exception), transaction.atomic():
        ApiRequestLog.objects.filter(pk=row.pk).update(status=200 if row.status != 200 else 201)
    with pytest.raises(Exception), transaction.atomic():
        ApiRequestLog.objects.filter(pk=row.pk).delete()


def test_hq_searches_and_exports_calls(api, owner, tess, manager, cindy):
    api(tess).get("/api/appointments")
    r = api(owner).get("/api/audit/requests?q=appointments")
    assert r.status_code == 200 and any(x["user"] == tess.pk for x in r.data["results"])
    csv = api(owner).get("/api/audit/requests?export=csv")
    assert csv.status_code == 200 and b"/api/appointments" in b"".join(csv.streaming_content)
    assert api(cindy).get("/api/audit/requests").status_code == 403


def test_downloads_and_record_views_go_in_the_business_trail(api, frontdesk, tess):
    from core.models import AuditLog
    api(frontdesk).get(f"/api/clients/{tess.client.pk}")
    assert AuditLog.objects.filter(action="request.view", entity="clients", entity_id=str(tess.client.pk)).exists()


def test_switch_all_products_on(api, owner, cindy):
    from catalog.models import Product
    Product.objects.update(is_active=False)
    assert api(cindy).post("/api/products/switch", {"on": True, "all_off": True}, format="json").status_code == 403
    r = api(owner).post("/api/products/switch", {"on": True, "all_off": True}, format="json")
    assert r.status_code == 200 and not Product.objects.filter(is_active=False).exists()
