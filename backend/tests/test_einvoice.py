"""LHDN MyInvois e-Invoices: document shape, signature, individual + consolidated flows (MyInvois faked)."""
import base64
import hashlib
import json
from datetime import timedelta
from decimal import Decimal

import pytest

from django.utils import timezone

from tests.conftest import at  # noqa: F401


def _validated_now():
    from datetime import datetime, timezone as dtz
    return datetime.now(dtz.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

COMPANY = {"name": "Seduisant Sdn Bhd", "tin": "C12345678090", "brn": "201901000005", "msic": "96020",
           "phone": "+60312345678", "email": "accounts@seduisant.my",
           "address": {"line1": "Lot 1, Jalan Mount Austin", "city": "Johor Bahru", "postcode": "81100", "state": "01"}}
BUYER = {"name": "Tess Ong", "tin": "IG12345678090", "id_type": "NRIC", "id_value": "900101-01-1234",
         "phone": "+60123456789", "email": "tess@example.com",
         "address": {"line1": "12 Jalan Bukit", "city": "Johor Bahru", "postcode": "81100", "state": "01"}}


class FakeMyInvois:
    def __init__(self, status="Valid"):
        self.calls, self.status, self.n = [], status, 0

    def __call__(self, client, method, path, data=None, headers=None, form=False):
        self.calls.append((method, path, data))
        if path == "/connect/token":
            return 200, {"access_token": "tok", "expires_in": 3600}
        if path.startswith("/api/v1.0/documentsubmissions/") and method == "POST":
            out = []
            for d in data["documents"]:
                self.n += 1
                out.append({"uuid": f"UUID{self.n:022d}", "invoiceCodeNumber": d["codeNumber"]})
            return 202, {"submissionUid": f"SUB{self.n:023d}", "acceptedDocuments": out, "rejectedDocuments": []}
        if path.startswith("/api/v1.0/documentsubmissions/"):
            return 200, {"documentSummary": [{"uuid": f"UUID{i:022d}", "status": self.status, "longId": f"LONG{i}",
                                              "dateTimeValidated": _validated_now()} for i in range(1, self.n + 1)]}
        if path.startswith("/api/v1.0/taxpayer/validate/"):
            return 200, {}
        if path.endswith("/details"):
            return 200, {"validationResults": {"validationSteps": [
                {"name": "Step03-TIN Validator", "error": {"error": "Invalid TIN", "innerError": [{"error": "Buyer TIN not found"}]}}]}}
        if "/state" in path:
            return 200, {"uuid": path.split("/")[4], "status": "Cancelled"}
        raise AssertionError(path)


@pytest.fixture
def lhdn(db, monkeypatch, settings):
    monkeypatch.setenv("MYINVOIS_CLIENT_ID", "id")
    monkeypatch.setenv("MYINVOIS_CLIENT_SECRET", "secret")
    monkeypatch.setenv("MYINVOIS_ENV", "sandbox")
    monkeypatch.delenv("MYINVOIS_CERT_P12_BASE64", raising=False)
    monkeypatch.setattr("time.sleep", lambda s: None)
    fake = FakeMyInvois()
    from sales import myinvois
    monkeypatch.setattr(myinvois.Client, "_http", lambda self, *a, **k: fake(self, *a, **k))
    from core.models import SystemSetting
    SystemSetting.objects.update_or_create(key="EINVOICE", defaults={"value": {**COMPANY, "tax_type": "06"}})
    return fake


def _paid(frontdesk, tess, jb, svc, price, when=None):
    from sales import services as sales
    s = svc["EY-002"]
    price = str(min(max(Decimal(price), s.min_price), s.max_price))
    inv = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                               lines=[{"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 1,
                                       "unit_price": price, "credits": []}])
    sales.mark_paid(inv, "CARD", inv.total, "", by=frontdesk)
    if when:
        type(inv).objects.filter(pk=inv.pk).update(paid_at=when)
    inv.refresh_from_db()
    return inv


def test_document_shape_matches_lhdn_ubl_json(db):
    from datetime import datetime, timezone as tz
    from sales import myinvois as M
    inv = M.build_invoice(code="INV-1", issued=datetime(2026, 12, 28, 3, 4, 5, tzinfo=tz.utc), supplier=COMPANY,
                          buyer={**BUYER, "address": BUYER["address"]}, payment_method="CARD",
                          lines=[{"id": 1, "description": "Facial", "qty": 1, "unit_price": Decimal("168"), "amount": Decimal("168")}])
    doc = json.loads(M.document_text(inv))
    assert doc["_D"].endswith("Invoice-2") and set(doc) == {"_D", "_A", "_B", "Invoice"}
    i = doc["Invoice"][0]
    assert i["InvoiceTypeCode"] == [{"_": "01", "listVersionID": "1.0"}]
    assert i["IssueDate"][0]["_"] == "2026-12-28" and i["IssueTime"][0]["_"] == "03:04:05Z"
    ids = {x["ID"][0]["schemeID"]: x["ID"][0]["_"] for x in i["AccountingSupplierParty"][0]["Party"][0]["PartyIdentification"]}
    assert ids == {"TIN": "C12345678090", "BRN": "201901000005", "SST": "NA", "TTX": "NA"}
    assert i["AccountingSupplierParty"][0]["Party"][0]["IndustryClassificationCode"][0]["_"] == "96020"
    assert i["PaymentMeans"][0]["PaymentMeansCode"][0]["_"] == "04"
    assert i["LegalMonetaryTotal"][0]["PayableAmount"] == [{"_": 168.0, "currencyID": "MYR"}]
    line = i["InvoiceLine"][0]
    assert line["Item"][0]["CommodityClassification"][0]["ItemClassificationCode"] == [{"_": "022", "listID": "CLASS"}]
    assert line["TaxTotal"][0]["TaxSubtotal"][0]["TaxCategory"][0]["ID"][0]["_"] == "06"


def test_signed_document_verifies_with_the_certificate(db, monkeypatch, tmp_path):
    """v1.1: the signature value verifies over the unsigned document, and the digests match what's embedded."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID
    from datetime import datetime, timezone as tz
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "MY"), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "LHDNM"),
                      x509.NameAttribute(NameOID.COMMON_NAME, "Trial LHDNM Sub CA V1")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(123456789).not_valid_before(datetime(2026, 1, 1)).not_valid_after(datetime(2027, 12, 31))
            .sign(key, hashes.SHA256()))
    p12 = pkcs12.serialize_key_and_certificates(b"s", key, cert, None, serialization.BestAvailableEncryption(b"pw"))
    monkeypatch.setenv("MYINVOIS_CERT_P12_BASE64", base64.b64encode(p12).decode())
    monkeypatch.setenv("MYINVOIS_CERT_PASSWORD", "pw")
    from sales import myinvois as M
    inv = M.build_invoice(code="INV-2", issued=datetime(2026, 12, 28, 3, 0, 0, tzinfo=tz.utc), supplier=COMPANY, buyer=BUYER,
                          lines=[{"id": 1, "description": "Facial", "amount": Decimal("100")}], version="1.1")
    text = M.document_text(inv, sign=True)
    doc = json.loads(text)
    body = doc["Invoice"][0]
    assert list(body)[0] == "UBLExtensions" and "Signature" in body
    assert list(body).index("Signature") == list(body).index("AccountingSupplierParty") - 1
    sig = body["UBLExtensions"][0]["UBLExtension"][0]["ExtensionContent"][0]["UBLDocumentSignatures"][0][
        "SignatureInformation"][0]["Signature"][0]
    unsigned = M.minify({"_D": doc["_D"], "_A": doc["_A"], "_B": doc["_B"], "_E": doc["_E"], "Invoice": [inv]}).encode()
    key.public_key().verify(base64.b64decode(sig["SignatureValue"][0]["_"]), unsigned, padding.PKCS1v15(), hashes.SHA256())
    refs = sig["SignedInfo"][0]["Reference"]
    assert refs[0]["DigestValue"][0]["_"] == base64.b64encode(hashlib.sha256(unsigned).digest()).decode()
    qp = sig["Object"][0]["QualifyingProperties"][0]
    assert refs[1]["DigestValue"][0]["_"] == base64.b64encode(hashlib.sha256(M.minify(qp).encode()).digest()).decode()
    cd = qp["SignedProperties"][0]["SignedSignatureProperties"][0]["SigningCertificate"][0]["Cert"][0]
    assert cd["IssuerSerial"][0]["X509IssuerName"][0]["_"] == "CN=Trial LHDNM Sub CA V1, O=LHDNM, C=MY"
    assert cd["IssuerSerial"][0]["X509SerialNumber"][0]["_"] == "123456789"


def test_client_asks_for_e_invoice(api, lhdn, frontdesk, tess, jb, svc):
    inv = _paid(frontdesk, tess, jb, svc, "168.00")
    r = api(frontdesk).post(f"/api/invoices/{inv.pk}/einvoice", {"buyer": BUYER}, format="json")
    assert r.status_code == 200, r.content
    assert r.data["status"] == "VALID" and r.data["kind"] == "INDIVIDUAL"
    assert r.data["link"] == f"https://preprod.myinvois.hasil.gov.my/{r.data['uuid']}/share/LONG1"
    post = next(c for c in lhdn.calls if c[0] == "POST" and "documentsubmissions" in c[1])
    sent = post[2]["documents"][0]
    text = base64.b64decode(sent["document"]).decode()
    assert sent["documentHash"] == hashlib.sha256(text.encode()).hexdigest() and sent["codeNumber"] == inv.code
    buyer_ids = {x["ID"][0]["schemeID"]: x["ID"][0]["_"] for x in
                 json.loads(text)["Invoice"][0]["AccountingCustomerParty"][0]["Party"][0]["PartyIdentification"]}
    assert buyer_ids["TIN"] == "IG12345678090" and buyer_ids["NRIC"] == "900101011234"
    # the invoice now shows it, the PDF carries the QR block, and a second request is refused
    d = api(frontdesk).get(f"/api/invoices/{inv.pk}").data
    assert d["einvoice"]["status"] == "VALID" and d["einvoice"]["link"]
    pdf = api(frontdesk).get(f"/api/invoices/{inv.pk}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    again = api(frontdesk).post(f"/api/invoices/{inv.pk}/einvoice", {"buyer": BUYER}, format="json")
    assert again.status_code == 400
    from core.models import AuditLog
    assert AuditLog.objects.filter(action="einvoice.issue").exists()


def test_buyer_details_are_checked_and_unpaid_refused(api, lhdn, frontdesk, tess, jb, svc):
    from sales import services as sales
    inv = _paid(frontdesk, tess, jb, svc, "100.00")
    bad = api(frontdesk).post(f"/api/invoices/{inv.pk}/einvoice", {"buyer": {"name": "Tess"}}, format="json")
    assert bad.status_code == 400 and "ID type" in str(bad.data)
    unpaid = sales.create_invoice(outlet=jb, client=tess.client, channel="POS", by=frontdesk,
                                  lines=[{"item_type": "SERVICE", "item_id": svc["EY-002"].pk, "qty": 1,
                                          "unit_price": str(svc["EY-002"].normal_price), "credits": []}])
    r = api(frontdesk).post(f"/api/invoices/{unpaid.pk}/einvoice", {"buyer": BUYER}, format="json")
    assert r.status_code == 400 and "paid" in str(r.data).lower()


def test_not_connected_says_so(api, frontdesk, tess, jb, svc, monkeypatch):
    monkeypatch.delenv("MYINVOIS_CLIENT_ID", raising=False)
    inv = _paid(frontdesk, tess, jb, svc, "100.00")
    r = api(frontdesk).post(f"/api/invoices/{inv.pk}/einvoice", {"buyer": BUYER}, format="json")
    assert r.status_code == 400 and "isn't connected" in str(r.data)


def test_monthly_consolidated_skips_individual_ones(api, lhdn, accounts, frontdesk, tess, jb, svc):
    last = (timezone.localdate().replace(day=1) - timedelta(days=1))
    when = timezone.make_aware(timezone.datetime(last.year, last.month, 10, 12, 0))
    a = _paid(frontdesk, tess, jb, svc, "100.00", when)
    b = _paid(frontdesk, tess, jb, svc, "250.00", when)
    c = _paid(frontdesk, tess, jb, svc, "80.00", when)
    from sales import einvoice as E
    E.issue_for_invoice(c, BUYER, frontdesk)            # c has its own e-Invoice
    cl = api(accounts)
    prev = cl.get(f"/api/einvoice/consolidate?year={last.year}&month={last.month}").data
    assert prev["individual"] == 1 and prev["month_over"] is True
    base = prev["count"]
    r = cl.post("/api/einvoice/consolidate", {"year": last.year, "month": last.month}, format="json")
    assert r.status_code == 200, r.content
    docs = r.data["documents"]
    assert docs and all(d["status"] == "VALID" and d["kind"] == "CONSOLIDATED" for d in docs), [(d["status"], d["errors"]) for d in docs]
    sent = [c2 for c2 in lhdn.calls if c2[0] == "POST" and "documentsubmissions" in c2[1]][-1][2]["documents"][0]
    body = json.loads(base64.b64decode(sent["document"]))["Invoice"][0]
    assert body["AccountingCustomerParty"][0]["Party"][0]["PartyIdentification"][0]["ID"][0]["_"] == "EI00000000010"
    assert body["InvoiceLine"][0]["Item"][0]["CommodityClassification"][0]["ItemClassificationCode"][0]["_"] == "004"
    assert "InvoicePeriod" in body
    a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db()
    assert a.einvoice.kind == "CONSOLIDATED" and c.einvoice.kind == "INDIVIDUAL"
    assert sum(d["line_count"] for d in docs) == base
    # nothing left to send for that month
    assert cl.post("/api/einvoice/consolidate", {"year": last.year, "month": last.month}, format="json").status_code == 400


def test_invalid_document_shows_lhdn_reasons_and_cancel_rules(api, lhdn, accounts, frontdesk, tess, jb, svc):
    lhdn.status = "Invalid"
    inv = _paid(frontdesk, tess, jb, svc, "100.00")
    from sales import einvoice as E
    doc = E.issue_for_invoice(inv, BUYER, frontdesk)
    assert doc.status == "INVALID" and "Buyer TIN not found" in doc.errors[0]
    # an invalid one doesn't block issuing again
    lhdn.status = "Valid"
    doc2 = E.issue_for_invoice(inv, BUYER, frontdesk)
    assert doc2.status == "VALID" and doc2.code == f"{inv.code}-2"
    cl = api(accounts)
    assert cl.post(f"/api/einvoices/{doc2.pk}/cancel", {"reason": "x"}, format="json").status_code == 400
    r = cl.post(f"/api/einvoices/{doc2.pk}/cancel", {"reason": "Wrong buyer details"}, format="json")
    assert r.status_code == 200 and r.data["status"] == "CANCELLED"


def test_access(api, lhdn, cindy, frontdesk, accounts, manager):
    assert api(cindy).get("/api/einvoices").status_code == 403
    assert api(frontdesk).get("/api/einvoices").status_code == 403          # front desk issues, doesn't manage
    assert api(accounts).get("/api/einvoices").status_code == 200
    assert api(manager).put("/api/einvoice/company", {"name": "x"}, format="json").status_code == 403
    r = api(accounts).put("/api/einvoice/company", {**COMPANY, "name": "Séduisant Group Sdn Bhd"}, format="json")
    assert r.status_code == 200 and r.data["supplier"]["name"] == "Séduisant Group Sdn Bhd" and r.data["supplier_missing"] == []
    assert api(accounts).post("/api/einvoice/test").data["ok"] is True


def test_sales_above_rm10k_are_left_out_of_consolidation(api, lhdn, accounts, frontdesk, tess, jb, svc):
    from sales import einvoice as E
    from sales.models import Invoice
    last = (timezone.localdate().replace(day=1) - timedelta(days=1))
    when = timezone.make_aware(timezone.datetime(last.year, last.month, 12, 12, 0))
    big = _paid(frontdesk, tess, jb, svc, "100.00", when)
    Invoice.objects.filter(pk=big.pk).update(total=Decimal("12000.00"))
    prev = api(accounts).get(f"/api/einvoice/consolidate?year={last.year}&month={last.month}").data
    assert [x["code"] for x in prev["over_limit"]] == [big.code]
    assert big.pk not in [i.pk for i, _ in E.consolidation_candidates(*E.month_range(last.year, last.month))]


def test_weekly_consolidated(api, lhdn, accounts, frontdesk, tess, jb, svc):
    from sales import einvoice as E
    last = (timezone.localdate().replace(day=1) - timedelta(days=1))
    day = last.replace(day=15)
    start, end = E.week_range(day)
    assert start.weekday() == 0 or start.day == 1
    assert end.month == day.month and (end - start).days <= 6
    when = timezone.make_aware(timezone.datetime(day.year, day.month, day.day, 12, 0))
    a = _paid(frontdesk, tess, jb, svc, "120.00", when)
    outside = _paid(frontdesk, tess, jb, svc, "90.00", when - timedelta(days=8))
    cl = api(accounts)
    prev = cl.get(f"/api/einvoice/consolidate?week={day.isoformat()}").data
    assert prev["weekly"] and prev["start"] == start.isoformat() and prev["period_over"]
    r = cl.post("/api/einvoice/consolidate", {"week": day.isoformat()}, format="json")
    assert r.status_code == 200, r.content
    a.refresh_from_db(); outside.refresh_from_db()
    assert a.einvoice and a.einvoice.code.startswith(f"CON-{start:%Y%m%d}")
    assert outside.einvoice is None or outside.einvoice.period_start != start
    # the month's consolidation then only picks up what the weeks didn't
    m = cl.get(f"/api/einvoice/consolidate?year={day.year}&month={day.month}").data
    assert not m["weekly"]
