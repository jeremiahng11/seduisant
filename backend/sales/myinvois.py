"""LHDN MyInvois (Malaysian e-Invoice) — API client, UBL 2.1 JSON document builder and the v1.1 digital signature.

Environments (sdk.myinvois.hasil.gov.my/faq):
  sandbox     API + identity preprod-api.myinvois.hasil.gov.my   portal preprod.myinvois.hasil.gov.my
  production  API + identity api.myinvois.hasil.gov.my           portal myinvois.hasil.gov.my
Credentials come from environment variables only (never the database or the code):
  MYINVOIS_ENV=sandbox|production, MYINVOIS_CLIENT_ID, MYINVOIS_CLIENT_SECRET
  optional signing certificate → documents go as version 1.1 (signed); without it, version 1.0 (unsigned):
  MYINVOIS_CERT_P12_BASE64 (the .p12/.pfx file, base64) and MYINVOIS_CERT_PASSWORD
"""
import base64
import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone as dt_tz
from decimal import ROUND_HALF_UP, Decimal

from django.core.cache import cache

HOSTS = {
    "sandbox": ("https://preprod-api.myinvois.hasil.gov.my", "https://preprod.myinvois.hasil.gov.my"),
    "production": ("https://api.myinvois.hasil.gov.my", "https://myinvois.hasil.gov.my"),
}
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
EXT = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"
SIG_ID = "urn:oasis:names:specification:ubl:signature:Invoice"
SIG_METHOD = "urn:oasis:names:specification:ubl:dsig:enveloped:xades"
SHA256 = "http://www.w3.org/2001/04/xmlenc#sha256"

GENERAL_PUBLIC_TIN = "EI00000000010"     # buyer TIN for consolidated e-Invoices / buyers with MyKad only
FOREIGN_BUYER_TIN = "EI00000000020"
CLASS_CONSOLIDATED = "004"
CLASS_OTHERS = "022"
STATES = {
    "01": "Johor", "02": "Kedah", "03": "Kelantan", "04": "Melaka", "05": "Negeri Sembilan", "06": "Pahang",
    "07": "Pulau Pinang", "08": "Perak", "09": "Perlis", "10": "Selangor", "11": "Terengganu", "12": "Sabah",
    "13": "Sarawak", "14": "Wilayah Persekutuan Kuala Lumpur", "15": "Wilayah Persekutuan Labuan",
    "16": "Wilayah Persekutuan Putrajaya", "17": "Not Applicable",
}
PAYMENT_CODES = {"CASH": "01", "CHEQUE": "02", "DUITNOW": "03", "TRANSFER": "03", "BANK": "03", "FPX": "03", "CARD": "04",
                 "CREDIT": "04", "DEBIT": "05", "EWALLET": "06"}      # anything else → 08 Others


class MyInvoisError(Exception):
    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status, self.body = status, body


def env():
    e = os.environ.get("MYINVOIS_ENV", "sandbox").strip().lower()
    return e if e in HOSTS else "sandbox"


def _cred(name):
    """Env value with stray spaces, newlines and wrapping quotes removed (common when pasting into Render)."""
    return (os.environ.get(name) or "").strip().strip('"').strip("'").strip()


def configured():
    return bool(_cred("MYINVOIS_CLIENT_ID") and _cred("MYINVOIS_CLIENT_SECRET"))


def signing_enabled():
    return bool(os.environ.get("MYINVOIS_CERT_P12_BASE64"))


def share_link(uuid, long_id):
    """The public validation link printed (and QR-coded) on the invoice."""
    if not (uuid and long_id):
        return ""
    return f"{HOSTS[env()][1]}/{uuid}/share/{long_id}"


# ───────────────────────── HTTP client ─────────────────────────

class Client:
    def __init__(self, timeout=30):
        if not configured():
            raise MyInvoisError("MyInvois isn't connected yet: MYINVOIS_CLIENT_ID and MYINVOIS_CLIENT_SECRET are not set.")
        self.api = HOSTS[env()][0]
        self.timeout = timeout

    def _http(self, method, path, data=None, headers=None, form=False):
        url = self.api + path
        body = None
        hdrs = {"Accept": "application/json", **(headers or {})}
        if data is not None:
            if form:
                body = urllib.parse.urlencode(data).encode()
                hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                body = json.dumps(data).encode()
                hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw) if raw else {}
            except ValueError:
                parsed = {"raw": raw[:500].decode(errors="replace")}
            raise MyInvoisError(_error_text(parsed) or f"MyInvois answered HTTP {e.code}", e.code, parsed)
        except urllib.error.URLError as e:
            raise MyInvoisError(f"Couldn't reach MyInvois ({e.reason}). Try again in a few minutes.")

    def token(self, force=False):
        key = f"myinvois:token:{env()}"
        tok = None if force else cache.get(key)
        if tok:
            return tok
        cid = _cred("MYINVOIS_CLIENT_ID")
        try:
            _, res = self._http("POST", "/connect/token", {
                "client_id": cid, "client_secret": _cred("MYINVOIS_CLIENT_SECRET"),
                "grant_type": "client_credentials", "scope": "InvoicingAPI"}, form=True)
        except MyInvoisError as e:
            if "invalid_client" in str(e) or "invalid_client" in json.dumps(e.body or {}):
                where = "SANDBOX (preprod)" if env() == "sandbox" else "PRODUCTION"
                raise MyInvoisError(
                    f"MyInvois {where} rejected Client ID …{cid[-4:]} (invalid_client). Check: (1) MYINVOIS_ENV matches "
                    f"where the credentials were made — preprod.myinvois.hasil.gov.my credentials only work with "
                    f"MYINVOIS_ENV=sandbox, myinvois.hasil.gov.my ones only with production; (2) the Client ID and a "
                    f"current Client Secret (1 or 2) are from the same ERP registration; (3) the secret hasn't expired "
                    f"or been regenerated.", e.status, e.body) from None
            raise
        tok = res.get("access_token")
        if not tok:
            raise MyInvoisError("MyInvois didn't return an access token. Check the Client ID and Client Secret.")
        cache.set(key, tok, max(60, int(res.get("expires_in", 3600)) - 120))
        return tok

    def call(self, method, path, data=None):
        try:
            return self._http(method, path, data, {"Authorization": f"Bearer {self.token()}"})[1]
        except MyInvoisError as e:
            if e.status == 401:      # token expired early: get a new one once
                return self._http(method, path, data, {"Authorization": f"Bearer {self.token(force=True)}"})[1]
            raise

    def submit(self, documents):
        """documents: [(code_number, json_text)] → submissionUid, acceptedDocuments, rejectedDocuments."""
        payload = {"documents": [{
            "format": "JSON", "document": base64.b64encode(text.encode()).decode(),
            "documentHash": hashlib.sha256(text.encode()).hexdigest(), "codeNumber": code} for code, text in documents]}
        return self.call("POST", "/api/v1.0/documentsubmissions/", payload)

    def submission(self, uid):
        return self.call("GET", f"/api/v1.0/documentsubmissions/{uid}?pageNo=1&pageSize=100")

    def details(self, uuid):
        return self.call("GET", f"/api/v1.0/documents/{uuid}/details")

    def cancel(self, uuid, reason):
        return self.call("PUT", f"/api/v1.0/documents/state/{uuid}/state", {"status": "cancelled", "reason": reason[:300]})

    def validate_tin(self, tin, id_type, id_value):
        path = f"/api/v1.0/taxpayer/validate/{urllib.parse.quote(tin)}?" + urllib.parse.urlencode(
            {"idType": id_type, "idValue": id_value})
        try:
            self.call("GET", path)
            return True
        except MyInvoisError as e:
            if e.status in (400, 404):
                return False
            raise


def _error_text(body):
    """Pull a readable message out of MyInvois' error shapes."""
    if not isinstance(body, dict):
        return ""
    err = body.get("error")
    if isinstance(err, dict):
        bits = [err.get("message") or err.get("error") or ""]
        for d in (err.get("details") or [])[:5]:
            bits.append(d.get("message") or d.get("error") or "")
        return "; ".join(b for b in bits if b)
    if isinstance(err, str):
        return body.get("error_description") or err
    return body.get("message") or body.get("title") or ""


def validation_errors(details):
    """Messages from GET /documents/{uuid}/details for an Invalid document."""
    out = []
    for step in ((details or {}).get("validationResults") or {}).get("validationSteps") or []:
        e = step.get("error")
        if not e:
            continue
        inner = e.get("innerError") or []
        if inner:
            out += [f"{step.get('name', '')}: {i.get('error') or i.get('errorMs') or ''}".strip(": ") for i in inner]
        else:
            out.append(f"{step.get('name', '')}: {e.get('error') or ''}".strip(": "))
    return out[:20]


# ───────────────────────── UBL 2.1 JSON ─────────────────────────

def v(value, **attrs):
    return [{"_": value, **attrs}]


def money(x, cur="MYR"):
    return [{"_": float(Decimal(x).quantize(Decimal("0.01"), ROUND_HALF_UP)), "currencyID": cur}]


def _address(a):
    lines = [ln for ln in (a.get("line1"), a.get("line2"), a.get("line3")) if ln] or ["NA"]
    out = {"CityName": v(a.get("city") or "NA")}
    if a.get("postcode"):
        out["PostalZone"] = v(a["postcode"])
    out["CountrySubentityCode"] = v(a.get("state") or "17")
    out["AddressLine"] = [{"Line": v(ln)} for ln in lines]
    out["Country"] = [{"IdentificationCode": v(a.get("country") or "MYS", listID="ISO3166-1", listAgencyID="6")}]
    return [out]


def supplier_party(s):
    party = {
        "IndustryClassificationCode": v(s["msic"], name=s.get("activity") or "Hairdressing and other beauty treatment"),
        "PartyIdentification": [
            {"ID": v(s["tin"], schemeID="TIN")},
            {"ID": v(s["brn"], schemeID="BRN")},
            {"ID": v(s.get("sst") or "NA", schemeID="SST")},
            {"ID": v(s.get("ttx") or "NA", schemeID="TTX")},
        ],
        "PostalAddress": _address(s.get("address") or {}),
        "PartyLegalEntity": [{"RegistrationName": v(s["name"])}],
        "Contact": [{"Telephone": v(s.get("phone") or "NA"), **({"ElectronicMail": v(s["email"])} if s.get("email") else {})}],
    }
    return [{"Party": [party]}]


def buyer_party(b):
    """b: name, tin, id_type (NRIC/PASSPORT/BRN/ARMY), id_value, sst, address{}, phone, email."""
    party = {
        "PartyIdentification": [
            {"ID": v(b.get("tin") or GENERAL_PUBLIC_TIN, schemeID="TIN")},
            {"ID": v(b.get("id_value") or "NA", schemeID=b.get("id_type") or "BRN")},
            {"ID": v(b.get("sst") or "NA", schemeID="SST")},
        ],
        "PostalAddress": _address(b.get("address") or {}),
        "PartyLegalEntity": [{"RegistrationName": v(b.get("name") or "General Public")}],
        "Contact": [{"Telephone": v(b.get("phone") or "NA"), **({"ElectronicMail": v(b["email"])} if b.get("email") else {})}],
    }
    return [{"Party": [party]}]


def _tax(amount, cur, tax_type, reason=""):
    cat = {"ID": v(tax_type)}
    if tax_type == "E":
        cat["TaxExemptionReason"] = v(reason or "Exempt")
    cat["TaxScheme"] = [{"ID": v("OTH", schemeID="UN/ECE 5153", schemeAgencyID="6")}]
    return [{"TaxAmount": money(0, cur), "TaxSubtotal": [{
        "TaxableAmount": money(amount, cur), "TaxAmount": money(0, cur), "Percent": v(0.0), "TaxCategory": [cat]}]}]


def build_invoice(*, code, issued, supplier, buyer, lines, currency="MYR", payment_method="", period=None,
                  tax_type="06", tax_reason="", version="1.0", rounding=Decimal("0")):
    """lines: [{id, description, qty, unit_price, amount, classification, unit}] — amounts are what the client paid.
    Séduisant isn't charging SST on these invoices, so tax is 0 with category 06 (not applicable) by default."""
    total = sum((Decimal(str(ln["amount"])) for ln in lines), Decimal("0"))
    inv = {
        "ID": v(code),
        "IssueDate": v(issued.strftime("%Y-%m-%d")),
        "IssueTime": v(issued.strftime("%H:%M:%SZ")),
        "InvoiceTypeCode": v("01", listVersionID=version),
        "DocumentCurrencyCode": v(currency),
        "TaxCurrencyCode": v(currency),
    }
    if period:
        inv["InvoicePeriod"] = [{"StartDate": v(period[0].isoformat()), "EndDate": v(period[1].isoformat()),
                                 "Description": v("Monthly")}]
    inv["AccountingSupplierParty"] = supplier_party(supplier)
    inv["AccountingCustomerParty"] = buyer_party(buyer)
    inv["PaymentMeans"] = [{"PaymentMeansCode": v(PAYMENT_CODES.get((payment_method or "").upper(), "08"))}]
    inv["TaxTotal"] = _tax(total, currency, tax_type, tax_reason)
    inv["LegalMonetaryTotal"] = [{
        "LineExtensionAmount": money(total, currency), "TaxExclusiveAmount": money(total, currency),
        "TaxInclusiveAmount": money(total, currency), "PayableAmount": money(total + Decimal(str(rounding or 0)), currency),
        **({"PayableRoundingAmount": money(Decimal(str(rounding)), currency)} if rounding else {})}]
    inv["InvoiceLine"] = []
    for ln in lines:
        amt = Decimal(str(ln["amount"]))
        inv["InvoiceLine"].append({
            "ID": v(str(ln["id"])),
            "InvoicedQuantity": v(float(ln.get("qty") or 1), unitCode=ln.get("unit") or "C62"),
            "LineExtensionAmount": money(amt, currency),
            "TaxTotal": _tax(amt, currency, tax_type, tax_reason),
            "Item": [{"CommodityClassification": [{"ItemClassificationCode": v(ln.get("classification") or CLASS_OTHERS,
                                                                               listID="CLASS")}],
                      "Description": v(str(ln["description"])[:300])}],
            "Price": [{"PriceAmount": money(ln.get("unit_price", amt), currency)}],
            "ItemPriceExtension": [{"Amount": money(amt, currency)}],
        })
    return inv


def minify(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def document_text(inv, sign=False):
    """The final JSON text to submit. With sign=True (certificate configured) it adds the v1.1 XAdES signature."""
    if not sign:
        return minify({"_D": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2", "_A": CAC, "_B": CBC,
                       "Invoice": [inv]})
    return _signed(inv)


# ───────────────────────── v1.1 signature ─────────────────────────
# Follows sdk.myinvois.hasil.gov.my/signature-creation-json: hash and sign the minified document without
# UBLExtensions / Signature, then add the enveloped XAdES signature block.

def _load_cert():
    from cryptography.hazmat.primitives.serialization import pkcs12
    raw = base64.b64decode(os.environ["MYINVOIS_CERT_P12_BASE64"])
    pwd = os.environ.get("MYINVOIS_CERT_PASSWORD", "")
    key, cert, _ = pkcs12.load_key_and_certificates(raw, pwd.encode() if pwd else None)
    if key is None or cert is None:
        raise MyInvoisError("The signing certificate file doesn't contain both a certificate and its private key.")
    return key, cert


def _issuer_name(cert):
    """Issuer as LHDN expects: other attributes first, then CN, E, OU, O, C — 'CN=..., E=..., O=..., C=MY'."""
    from cryptography.x509.oid import NameOID
    short = {NameOID.COMMON_NAME: "CN", NameOID.EMAIL_ADDRESS: "E", NameOID.ORGANIZATIONAL_UNIT_NAME: "OU",
             NameOID.ORGANIZATION_NAME: "O", NameOID.COUNTRY_NAME: "C", NameOID.LOCALITY_NAME: "L",
             NameOID.STATE_OR_PROVINCE_NAME: "ST", NameOID.ORGANIZATION_IDENTIFIER: "organizationIdentifier",
             NameOID.SERIAL_NUMBER: "serialNumber"}
    pairs = [(short.get(a.oid, a.oid.dotted_string), a.value) for a in cert.issuer]
    tail = ["CN", "E", "OU", "O", "C"]
    head = [p for p in pairs if p[0] not in tail]
    ordered = head + [p for k in tail for p in pairs if p[0] == k]
    return ", ".join(f"{k}={val}" for k, val in ordered)


def _signed(inv, now=None):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    key, cert = _load_cert()
    base = {"_D": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2", "_A": CAC, "_B": CBC, "_E": EXT}
    unsigned = minify({**base, "Invoice": [inv]}).encode()
    doc_digest = base64.b64encode(hashlib.sha256(unsigned).digest()).decode()
    sig_value = base64.b64encode(key.sign(unsigned, padding.PKCS1v15(), hashes.SHA256())).decode()
    der = cert.public_bytes(serialization.Encoding.DER)
    cert_b64 = base64.b64encode(der).decode()
    cert_digest = base64.b64encode(hashlib.sha256(der).digest()).decode()
    issuer, serial = _issuer_name(cert), str(cert.serial_number)
    signing_time = (now or datetime.now(dt_tz.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    issuer_serial = {"X509IssuerName": v(issuer), "X509SerialNumber": v(serial)}
    qualifying = {"Target": "signature", "SignedProperties": [{
        "Id": "id-xades-signed-props",
        "SignedSignatureProperties": [{
            "SigningTime": v(signing_time),
            "SigningCertificate": [{"Cert": [{
                "CertDigest": [{"DigestMethod": v("", Algorithm=SHA256), "DigestValue": v(cert_digest)}],
                "IssuerSerial": [issuer_serial]}]}]}]}]}
    props_digest = base64.b64encode(hashlib.sha256(minify(qualifying).encode()).digest()).decode()
    signature = {
        "Id": "signature",
        "SignedInfo": [{
            "SignatureMethod": v("", Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"),
            "Reference": [
                {"Id": "id-doc-signed-data", "URI": "", "DigestMethod": v("", Algorithm=SHA256),
                 "DigestValue": v(doc_digest)},
                {"Type": "http://uri.etsi.org/01903/v1.3.2#SignedProperties", "URI": "#id-xades-signed-props",
                 "DigestMethod": v("", Algorithm=SHA256), "DigestValue": v(props_digest)},
            ]}],
        "SignatureValue": v(sig_value),
        "KeyInfo": [{"X509Data": [{"X509Certificate": v(cert_b64), "X509SubjectName": v(issuer),
                                   "X509IssuerSerial": [issuer_serial]}]}],
        "Object": [{"QualifyingProperties": [qualifying]}],
    }
    ext = {"UBLExtension": [{"ExtensionURI": v(SIG_METHOD), "ExtensionContent": [{"UBLDocumentSignatures": [{
        "SignatureInformation": [{"ID": v("urn:oasis:names:specification:ubl:signature:1"),
                                  "ReferencedSignatureID": v(SIG_ID), "Signature": [signature]}]}]}]}]}
    signed = {"UBLExtensions": [ext]}
    for k, val in inv.items():           # Signature goes right before the supplier, as in the LHDN samples
        if k == "AccountingSupplierParty":
            signed["Signature"] = [{"ID": v(SIG_ID), "SignatureMethod": v(SIG_METHOD)}]
        signed[k] = val
    return minify({**base, "Invoice": [signed]})
