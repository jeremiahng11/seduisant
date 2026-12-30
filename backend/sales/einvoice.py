"""LHDN e-Invoices for Séduisant sales.

Two ways a paid sale reaches LHDN (IRBM e-Invoice Guideline):
  • the client asks for an e-Invoice → one e-Invoice for that sale with her tax details (TIN, MyKad/passport/BRN);
  • every other sale goes into the monthly consolidated e-Invoice (buyer = General Public, classification 004),
    which must be sent within 7 days after the month ends.
"""
import calendar
import re
import time
from datetime import date, datetime, timedelta, timezone as dt_tz
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core import audit, conf
from core.errors import BusinessError
from sales import myinvois as M
from sales.models import EInvoice, Invoice

CONSOLIDATE_LIMIT = Decimal("10000")   # from 1 Jan 2026 a sale above RM10,000 needs its own e-Invoice (LHDN)
CHUNK = 200                     # receipts per consolidated document (stays well under LHDN's 300 KB per document)
OPEN = (EInvoice.Status.SUBMITTED, EInvoice.Status.VALID)    # an invoice in one of these is already reported
CANCEL_HOURS = 72
TIN_RE = re.compile(r"^(IG|C|CS|D|E|F|FA|PT|TA|TC|TN|TR|TP|J|LE|EI)\d{6,13}$", re.I)


def supplier():
    s = dict(conf.get("EINVOICE") or {})
    s["address"] = dict(s.get("address") or {})
    return s


def supplier_missing(s=None):
    s = s or supplier()
    need = [("name", "Company name"), ("tin", "Tax number (TIN)"), ("brn", "Business registration number"),
            ("msic", "MSIC code"), ("phone", "Phone")]
    miss = [label for k, label in need if not str(s.get(k) or "").strip()]
    a = s.get("address") or {}
    if not a.get("line1"):
        miss.append("Address")
    if not a.get("city"):
        miss.append("City")
    if not a.get("state"):
        miss.append("State")
    return miss


def status_info():
    s = supplier()
    return {"env": M.env(), "connected": M.configured(), "signing": M.signing_enabled(),
            "version": "1.1" if M.signing_enabled() else "1.0", "portal": M.HOSTS[M.env()][1],
            "supplier": s, "supplier_missing": supplier_missing(s), "states": M.STATES}


def _ready():
    if not M.configured():
        raise BusinessError("einvoice_not_connected", "MyInvois isn't connected yet. Add the Client ID and Client "
                                                      "Secret on the server first (see e-Invoice → Setup).")
    miss = supplier_missing()
    if miss:
        raise BusinessError("einvoice_company", "Fill in the company details for e-Invoices first: " + ", ".join(miss))


def _now():
    return datetime.now(dt_tz.utc).replace(microsecond=0) - timedelta(seconds=30)   # LHDN rejects future times


def _lines_for(inv):
    out = []
    for i, ln in enumerate(inv.lines.select_related("service", "package", "product"), 1):
        amt = ln.amount - (ln.refunded or Decimal("0"))
        if amt <= 0:
            continue
        out.append({"id": i, "description": ln.item.name if not ln.description else f"{ln.item.name} — {ln.description}",
                    "qty": ln.qty, "unit_price": ln.unit_price, "amount": amt, "classification": M.CLASS_OTHERS})
    return out


def clean_buyer(b):
    b = {k: (v.strip() if isinstance(v, str) else v) for k, v in (b or {}).items()}
    errs = []
    if not b.get("name"):
        errs.append("Buyer's name (as on MyKad / company registration)")
    id_type = (b.get("id_type") or "").upper()
    if id_type not in ("NRIC", "PASSPORT", "BRN", "ARMY"):
        errs.append("ID type: MyKad (NRIC), passport, business registration (BRN) or army number")
    if not b.get("id_value"):
        errs.append("ID number")
    tin = (b.get("tin") or "").upper().replace(" ", "")
    if not tin:
        tin = M.FOREIGN_BUYER_TIN if id_type == "PASSPORT" else M.GENERAL_PUBLIC_TIN
    elif not TIN_RE.match(tin):
        errs.append("Tax number (TIN) looks wrong — e.g. IG12345678090 for a person, C12345678090 for a company")
    a = dict(b.get("address") or {})
    for k, label in (("line1", "Address"), ("city", "City"), ("state", "State")):
        if not a.get(k):
            errs.append(label)
    if not b.get("phone"):
        errs.append("Phone")
    if errs:
        raise BusinessError("einvoice_buyer", "Please fill in: " + "; ".join(errs))
    id_value = re.sub(r"[\s-]", "", b["id_value"]) if id_type == "NRIC" else b["id_value"]
    return {"name": b["name"][:300], "tin": tin, "id_type": id_type, "id_value": id_value[:30],
            "sst": b.get("sst") or "", "email": b.get("email") or "", "phone": b["phone"][:20],
            "address": {"line1": a.get("line1", "")[:150], "line2": a.get("line2", "")[:150],
                        "city": a.get("city", "")[:50], "postcode": a.get("postcode", "")[:10],
                        "state": a.get("state") if a.get("state") in M.STATES else "17",
                        "country": a.get("country") or "MYS"}}


def issue_for_invoice(inv, buyer, by):
    """An e-Invoice for one paid sale, at the client's request."""
    _ready()
    if inv.status != Invoice.Status.PAID:
        raise BusinessError("not_paid", "Only paid invoices can get an e-Invoice")
    if inv.einvoice_id and inv.einvoice.status in OPEN:
        raise BusinessError("einvoice_exists", "This sale already has an e-Invoice"
                            + (" in the monthly consolidated e-Invoice" if inv.einvoice.kind == EInvoice.Kind.CONSOLIDATED else ""))
    b = clean_buyer(buyer)
    lines = _lines_for(inv)
    if not lines:
        raise BusinessError("nothing_to_report", "Nothing left on this invoice after refunds")
    s = supplier()
    if b["tin"] not in (M.GENERAL_PUBLIC_TIN, M.FOREIGN_BUYER_TIN):
        if not M.Client().validate_tin(b["tin"], b["id_type"], b["id_value"]):
            raise BusinessError("einvoice_tin", "LHDN doesn't recognise that tax number with that ID number. "
                                                "Please check both with the client.")
    seq = EInvoice.objects.filter(code__startswith=inv.code).count()
    code = inv.code if not seq else f"{inv.code}-{seq + 1}"
    issued = _now()
    doc_json = M.build_invoice(code=code, issued=issued, supplier=s, buyer=b, lines=lines, currency=inv.currency,
                               payment_method=inv.payment_method, tax_type=s.get("tax_type") or "06",
                               tax_reason=s.get("tax_reason") or "",
                               version="1.1" if M.signing_enabled() else "1.0", rounding=inv.rounding)
    doc = EInvoice.objects.create(kind=EInvoice.Kind.INDIVIDUAL, code=code, env=M.env(), buyer=b,
                                  version="1.1" if M.signing_enabled() else "1.0",
                                  total=sum((l["amount"] for l in lines), Decimal("0")), line_count=len(lines),
                                  document=M.document_text(doc_json, sign=M.signing_enabled()), created_by=by)
    Invoice.objects.filter(pk=inv.pk).update(einvoice=doc)
    audit.log("einvoice.issue", actor=by, outlet=inv.outlet_id, entity="EInvoice", entity_id=doc.pk,
              after={"invoice": inv.code, "buyer": b["name"], "tin": b["tin"], "total": str(doc.total)})
    return submit(doc)


def month_range(year, month):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def week_range(day):
    """Monday–Sunday week containing `day`, clipped to its month (a consolidated e-Invoice never spans two months)."""
    start = max(day - timedelta(days=day.weekday()), day.replace(day=1))
    end = min(day - timedelta(days=day.weekday()) + timedelta(days=6),
              date(day.year, day.month, calendar.monthrange(day.year, day.month)[1]))
    return start, end


def consolidation_candidates(start, end, with_big=False):
    qs = (Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__date__gte=start, paid_at__date__lte=end)
          .exclude(einvoice__status__in=OPEN).order_by("paid_at", "pk"))
    out, big = [], []
    for inv in qs:
        net = inv.total - (inv.refunded or Decimal("0"))
        if net > CONSOLIDATE_LIMIT:
            big.append(inv)
        elif net > 0:
            out.append((inv, net))
    return (out, big) if with_big else out


def consolidation_preview(start, end):
    cands, big = consolidation_candidates(start, end, with_big=True)
    done = EInvoice.objects.filter(kind=EInvoice.Kind.CONSOLIDATED, period_start=start, status__in=OPEN)
    deadline = end + timedelta(days=7)
    return {"start": start.isoformat(), "end": end.isoformat(), "year": start.year, "month": start.month,
            "weekly": (start, end) != month_range(start.year, start.month), "count": len(cands), "total": str(sum((n for _, n in cands), Decimal("0"))),
            "document_count": (len(cands) + CHUNK - 1) // CHUNK, "already_sent": done.count(),
            "deadline": deadline.isoformat(), "month_over": timezone.localdate() > end, "period_over": timezone.localdate() > end,
            "over_limit": [{"id": i.pk, "code": i.code, "client": i.client.user.name if i.client_id else "Walk-in",
                            "total": str(i.total)} for i in big],
            "individual": Invoice.objects.filter(status=Invoice.Status.PAID, paid_at__date__gte=start,
                                                 paid_at__date__lte=end, einvoice__kind=EInvoice.Kind.INDIVIDUAL,
                                                 einvoice__status__in=OPEN).count()}


def consolidate(start, end, by):
    """Send the consolidated e-Invoice(s) — for a month or a week — for every paid sale not yet reported."""
    _ready()
    if timezone.localdate() <= end:
        raise BusinessError("month_not_over", "The consolidated e-Invoice is sent after the period ends")
    cands = consolidation_candidates(start, end)
    if not cands:
        raise BusinessError("nothing_to_report", "Every paid sale in this period is already in an e-Invoice")
    weekly = (start, end) != month_range(start.year, start.month)
    s = supplier()
    general = {"name": "General Public", "tin": M.GENERAL_PUBLIC_TIN, "id_type": "BRN", "id_value": "NA",
               "phone": "NA", "address": {"line1": "NA", "city": "NA", "state": "17", "country": "MYS"}}
    signed = M.signing_enabled()
    docs = []
    base = f"CON-{start:%Y%m%d}" if weekly else f"CON-{start:%Y%m}"
    n0 = EInvoice.objects.filter(code__startswith=base).count()
    for i in range(0, len(cands), CHUNK):
        chunk = cands[i:i + CHUNK]
        lines = [{"id": k + 1, "description": f"Receipt {inv.code} ({timezone.localtime(inv.paid_at):%d/%m/%Y})",
                  "qty": 1, "unit_price": net, "amount": net, "classification": M.CLASS_CONSOLIDATED}
                 for k, (inv, net) in enumerate(chunk)]
        code = f"{base}-{n0 + len(docs) + 1:02d}"
        doc_json = M.build_invoice(code=code, issued=_now(), supplier=s, buyer=general, lines=lines,
                                   period=(start, end), tax_type=s.get("tax_type") or "06",
                                   tax_reason=s.get("tax_reason") or "", version="1.1" if signed else "1.0")
        with transaction.atomic():
            doc = EInvoice.objects.create(kind=EInvoice.Kind.CONSOLIDATED, code=code, env=M.env(),
                                          version="1.1" if signed else "1.0", period_start=start, period_end=end,
                                          total=sum((n for _, n in chunk), Decimal("0")), line_count=len(chunk),
                                          document=M.document_text(doc_json, sign=signed), created_by=by)
            Invoice.objects.filter(pk__in=[inv.pk for inv, _ in chunk]).update(einvoice=doc)
        audit.log("einvoice.consolidate", actor=by, entity="EInvoice", entity_id=doc.pk,
                  after={"code": code, "period": f"{start} – {end}", "weekly": weekly, "receipts": len(chunk),
                         "total": str(doc.total)})
        docs.append(submit(doc, wait=False))
    for d in docs:
        if d.status == EInvoice.Status.SUBMITTED:
            refresh(d, wait=True)
    return docs


def submit(doc, wait=True):
    try:
        res = M.Client().submit([(doc.code, doc.document)])
    except M.MyInvoisError as e:
        doc.status, doc.errors = EInvoice.Status.FAILED, [str(e)]
        doc.save(update_fields=["status", "errors"])
        return doc
    doc.submission_uid = res.get("submissionUid") or res.get("submissionUID") or ""
    doc.submitted_at = timezone.now()
    acc = res.get("acceptedDocuments") or []
    rej = res.get("rejectedDocuments") or []
    if acc:
        doc.uuid, doc.status = acc[0].get("uuid", ""), EInvoice.Status.SUBMITTED
    else:
        doc.status = EInvoice.Status.REJECTED
        doc.errors = [M._error_text({"error": r.get("error")}) or "Rejected" for r in rej] or ["Rejected by MyInvois"]
    doc.save()
    if doc.status == EInvoice.Status.SUBMITTED and wait:
        refresh(doc, wait=True)
    return doc


def refresh(doc, wait=False):
    """Ask LHDN how the document is doing. With wait=True, keep asking for a few seconds (validation is usually quick)."""
    if not doc.submission_uid or doc.status not in (EInvoice.Status.SUBMITTED, EInvoice.Status.VALID):
        return doc
    c = M.Client()
    tries = 4 if wait else 1
    for n in range(tries):
        try:
            res = c.submission(doc.submission_uid)
        except M.MyInvoisError as e:
            doc.errors = [str(e)]
            break
        mine = next((d for d in res.get("documentSummary") or [] if d.get("uuid") == doc.uuid), None)
        st = (mine or {}).get("status", "")
        if mine:
            doc.long_id = mine.get("longId") or doc.long_id
        if st == "Valid":
            doc.status = EInvoice.Status.VALID
            doc.validated_at = doc.validated_at or _parse(mine.get("dateTimeValidated")) or timezone.now()
            doc.errors = []
            break
        if st == "Invalid":
            doc.status = EInvoice.Status.INVALID
            try:
                doc.errors = M.validation_errors(c.details(doc.uuid)) or ["LHDN marked it invalid"]
            except M.MyInvoisError as e:
                doc.errors = [str(e)]
            break
        if st == "Cancelled":
            doc.status = EInvoice.Status.CANCELLED
            doc.cancelled_at = doc.cancelled_at or timezone.now()
            break
        if n < tries - 1:
            time.sleep(2)
    doc.checked_at = timezone.now()
    doc.save()
    return doc


def _parse(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def cancel(doc, reason, by):
    if doc.status != EInvoice.Status.VALID:
        raise BusinessError("cannot_cancel", "Only a validated e-Invoice can be cancelled")
    if doc.validated_at and timezone.now() - doc.validated_at > timedelta(hours=CANCEL_HOURS):
        raise BusinessError("cancel_window", "LHDN only allows cancelling within 72 hours of validation. "
                                             "After that a credit or refund note is needed.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise BusinessError("reason_required", "Give a reason for cancelling")
    M.Client().cancel(doc.uuid, reason)
    doc.status, doc.cancelled_at, doc.cancel_reason = EInvoice.Status.CANCELLED, timezone.now(), reason[:300]
    doc.save(update_fields=["status", "cancelled_at", "cancel_reason"])
    audit.log("einvoice.cancel", actor=by, entity="EInvoice", entity_id=doc.pk, after={"code": doc.code, "reason": reason})
    return doc


def refresh_pending():
    if not M.configured():
        return 0
    n = 0
    for doc in EInvoice.objects.filter(status=EInvoice.Status.SUBMITTED, env=M.env())[:50]:
        refresh(doc)
        n += 1
    return n
