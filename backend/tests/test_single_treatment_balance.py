import pytest

pytestmark = pytest.mark.django_db


def test_single_treatment_sale_can_be_booked_later(api, frontdesk, tess, jb, svc):
    """1 × a treatment sold with no booking goes into her balance, so staff can book it later (once)."""
    from people.models import PackageBalance
    c = tess.client
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": c.pk, "lines": [
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1},
        {"item_type": "SERVICE", "item_id": svc["BC-003"].pk, "qty": 1}]}, format="json").data
    bals = PackageBalance.objects.filter(client=c, reference=inv["code"])
    assert bals.count() == 2 and all(b.sessions_left == 0 and b.sessions_locked == 1 for b in bals)   # locked until paid
    api(frontdesk).post(f"/api/invoices/{inv['id']}/pay", {"method": "CASH", "amount": inv["total"]}, format="json")
    assert all(b.sessions_left == 1 and b.sessions_locked == 0 for b in bals.all())
    # it shows among her purchased treatments for booking
    rows = api(frontdesk).get(f"/api/clients/{c.pk}/packages").data
    rows = rows.get("results", rows) if isinstance(rows, dict) else rows
    assert {r["service"] for r in rows if r["reference"] == inv["code"]} == {svc["FC-024"].pk, svc["BC-003"].pk}


def test_single_treatment_with_booking_is_not_doubled(api, frontdesk, tess, jb, svc, cindy):
    """Booked together with the sale: booked as it is, no extra session in her balance."""
    from datetime import timedelta
    from django.utils import timezone
    from people.models import PackageBalance
    start = (timezone.localtime() + timedelta(days=2)).replace(hour=11, minute=0, second=0, microsecond=0)
    r = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "client": tess.client.pk, "lines": [
        {"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}],
        "booking": {"therapist": cindy.staff_profile.pk, "start": start.isoformat(),
                    "end": (start + timedelta(minutes=svc["FC-024"].duration_min)).isoformat()}}, format="json")
    assert r.status_code in (200, 201), r.data
    api(frontdesk).post(f"/api/invoices/{r.data['id']}/pay", {"method": "CASH", "amount": r.data["total"]}, format="json")
    assert not PackageBalance.objects.filter(client=tess.client, reference=r.data["code"]).exists()
