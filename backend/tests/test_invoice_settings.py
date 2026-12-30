"""Invoice logo and Terms & Conditions set by HQ, printed on every invoice."""
import io

import pytest
from PIL import Image

pytestmark = pytest.mark.django_db


def _png():
    b = io.BytesIO()
    Image.new("RGBA", (300, 100), (141, 87, 31, 255)).save(b, "PNG")
    b.seek(0)
    b.name = "logo.png"
    return b


def test_logo_and_terms(api, owner, frontdesk, jb, svc):
    assert api(frontdesk).post("/api/settings/invoice", {"terms": "x"}, format="multipart").status_code == 403
    r = api(owner).post("/api/settings/invoice", {"logo": _png(), "terms": "Packages are non-refundable.\nValid 12 months."}, format="multipart")
    assert r.status_code == 200, r.data
    assert r.data["logo"].startswith("data:image/png;base64,") and "non-refundable" in r.data["terms"]
    inv = api(frontdesk).post("/api/invoices", {"outlet": jb.pk, "lines": [{"item_type": "SERVICE", "item_id": svc["FC-024"].pk, "qty": 1}]}, format="json").data
    pdf = api(frontdesk).get(f"/api/invoices/{inv['id']}/pdf")
    assert pdf.status_code == 200 and len(pdf.content) > 2000
    from sales.invoice_pdf import render
    from sales.models import Invoice
    assert b"/Image" in render(Invoice.objects.get(pk=inv["id"]))
    r = api(owner).post("/api/settings/invoice", {"remove_logo": "1"}, format="multipart")
    assert r.data["logo"] is None
