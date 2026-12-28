def test_beautician_sends_package_client_pays_and_gets_sessions(api, cindy, tess, jb):
    from catalog.models import Package
    pkg = Package.objects.filter(is_active=True, outlets=jb).first()
    r = api(cindy).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "channel": "POS", "send": False,
        "lines": [{"item_type": "PACKAGE", "item_id": pkg.pk, "qty": 1, "unit_price": str(pkg.normal_price),
                   "credits": [{"staff_id": cindy.staff_profile.pk, "share": 100}]}]}, format="json")
    assert r.status_code in (200, 201), r.data
    inv = r.data["id"]
    assert api(cindy).post(f"/api/invoices/{inv}/send", {}, format="json").status_code == 200
    mine = api(tess).get("/api/invoices?status=UNPAID").data
    rows = mine["results"] if isinstance(mine, dict) else mine
    assert inv in [i["id"] for i in rows]
    assert api(tess).post(f"/api/invoices/{inv}/checkout", {}, format="json").data["status"] == "PAID"
    assert tess.client.packages.filter(package=pkg, sessions_left=pkg.sessions).exists()
