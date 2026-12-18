"""HQ edits the menu: outlets, on/off, adding items — all audited; staff can't."""
from core.models import AuditLog, Outlet


def test_hq_edits_outlets_and_switch(db, api, hq, frontdesk):
    from catalog.models import Service
    s = Service.objects.filter(is_active=True).first()
    ids = list(Outlet.objects.values_list("id", flat=True)[:1])
    assert api(frontdesk).patch(f"/api/services/{s.id}", {"outlets": ids}, format="json").status_code == 403
    r = api(hq).patch(f"/api/services/{s.id}", {"outlets": ids}, format="json")
    assert r.status_code == 200 and r.data["outlets"] == ids
    assert AuditLog.objects.filter(action="catalog.change", entity_id=str(s.id)).exists()
    r = api(hq).patch(f"/api/services/{s.id}", {"is_active": False}, format="json")
    assert r.status_code == 200 and r.data["is_active"] is False
    assert s.id not in [x["id"] for x in api().get("/api/services?limit=500").data["results"]]   # gone for clients


def test_hq_adds_service_and_search(db, api, hq):
    from catalog.models import Category
    cat = Category.objects.first()
    body = {"sku": "NEW-001", "name": "Glow Facial Deluxe", "category": cat.id, "normal_price": "150", "min_price": "120",
            "max_price": "200", "duration_min": 75, "outlets": list(Outlet.objects.values_list("id", flat=True))}
    r = api(hq).post("/api/services", body, format="json")
    assert r.status_code == 201, r.data
    assert AuditLog.objects.filter(action="catalog.create", after__sku="NEW-001").exists()
    r = api(hq).post("/api/services", body | {"sku": "NEW-002", "min_price": "160"}, format="json")
    assert r.status_code == 400                                            # normal below minimum
    found = api(hq).get("/api/services?q=glow%20facial").data["results"]
    assert [x["sku"] for x in found] == ["NEW-001"]


def test_large_catalogue_pages(db, api, hq):
    from catalog.models import Category, Service
    cat = Category.objects.first()
    Service.objects.bulk_create([Service(sku=f"BULK-{i}", name=f"Bulk {i}", category=cat, normal_price=1, min_price=1,
                                         max_price=1) for i in range(600)])
    r = api(hq).get("/api/services?limit=500&offset=0").data
    assert len(r["results"]) == 500 and r["next"]
