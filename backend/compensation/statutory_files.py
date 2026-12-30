"""The monthly text files a Malaysian employer uploads:

  EPF Form A        KWSP i-Akaun (Employer) → Contribution → Upload file (TXT). KWSP's contribution month is the month
                    AFTER the wages (wages of January → February).
  PERKESO           ASSIST portal, the combined SOCSO + EIS + LINDUNG 24 Jam (SKBBK) file (the only format accepted
                    from 1 October 2026). Month = the wages' month.
  LHDN PCB (CP39)   e-PCB Plus / e-Data PCB text file. Month = the month of the deduction.

Layouts follow PERKESO's "Combine SOCSO + EIS Contribution Text File Format" v2.x (Feb 2026), LHDN's "Specification for
MTD Calculations Using Computerized Calculation" Exhibits 4–5, and the EPF Form A layout published in Bank Muamalat's
iBiz File Format Specification v11.0 §4.1 (KWSP publishes no field list itself). Ported from the MIT-licensed
afiqiqmal/malaysia-statutory-files. Check the first upload to each portal carefully.

The files hold identity numbers and wages: payroll managers only, every download is in the audit log, nothing is
written to disk on the server.
"""
import calendar
import re
import unicodedata
from datetime import date
from decimal import Decimal

from core.errors import BusinessError

PUNCT = "@()'/-,."
D = Decimal


class Problems(Exception):
    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = problems


class _Draft:
    def __init__(self):
        self.lines, self.problems = [], []

    def line(self, prefix, subject):
        ln = _Line(self, prefix, subject)
        self.lines.append(ln)
        return ln

    def problem(self, subject, text):
        msg = f"{subject}: {text}"
        if msg not in self.problems:
            self.problems.append(msg)

    def file(self, name, total, count):
        if not count:
            self.problems.append("The file has nobody in it.")
        if self.problems:
            raise Problems(self.problems)
        return {"name": name, "content": "\r\n".join(x.text for x in self.lines) + "\r\n", "total_sen": total, "count": count}


def plain(v):
    s = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode().upper()
    s = re.sub(r"[^A-Z0-9 " + re.escape(PUNCT) + r"]+", "", s)
    return re.sub(r" {2,}", " ", s).strip()


def letters(v):
    return re.sub(r"[^A-Za-z0-9]+", "", str(v or "")).upper()


class _Line:
    def __init__(self, draft, prefix, subject):
        self.d, self.text, self.subject = draft, prefix, subject

    def _fit(self, v, n, what, required):
        if required and v == "":
            self.d.problem(self.subject, f"the {what} is missing.")
        if len(v) > n:
            self.d.problem(self.subject, f"the {what} is longer than {n} characters.")
        return v

    def words(self, v, n):
        self.text += plain(v)[:n].ljust(n)
        return self

    def name(self, v, n, what="name"):
        if not re.search(r"[A-Z]", plain(v)):
            self.d.problem(self.subject, f"the {what} is missing." if not str(v or "").strip() else
                           f'the {what} "{v}" cannot be written in the letters A to Z.')
        return self.words(v, n)

    def code(self, v, n, what, required=False):
        self.text += self._fit(letters(v), n, what, required).ljust(n)
        return self

    def digits(self, v, n, what, required=False):
        self.text += self._fit(re.sub(r"\D+", "", str(v or "")), n, what, required).rjust(n, "0")
        return self

    def ic(self, v, blank=" "):
        digits = re.sub(r"[\s-]+", "", str(v or ""))
        if digits and not re.fullmatch(r"\d{12}", digits):
            self.d.problem(self.subject, "the MyKad number does not have 12 digits.")
        self.text += digits if digits else blank * 12
        return self

    def _amt(self, sen, what):
        if sen < 0:
            self.d.problem(self.subject, f"the {what} is below zero.")
        return str(abs(int(sen)))

    def sen(self, sen, n, what):
        return self.digits(self._amt(sen, what), n, what)

    def ringgit(self, sen, n, what):
        if int(sen) % 100:
            self.d.problem(self.subject, f"the {what} has sen; EPF takes whole ringgit.")
        return self.digits(str(abs(int(sen)) // 100), n, what)

    def spaced_sen(self, sen, n, what):
        self.text += self._fit(self._amt(sen, what).rjust(4, "0"), n, what, False).rjust(n)
        return self

    def raw(self, t):
        self.text += t
        return self

    def spaces(self, n):
        return self.raw(" " * n)


def _sen(v):
    return int((D(str(v or 0)) * 100).quantize(D("1")))


# ---------------------------------------------------------------- employer details
EMPLOYER_FIELDS = {
    "name": "Company name (as registered)", "registration_no": "SSM registration no.",
    "epf_no": "EPF employer no.", "socso_code": "PERKESO employer code", "tax_e_no": "LHDN employer no. (E)",
    "tax_branch_e_no": "LHDN branch E no. (if any)", "contact_name": "Contact person", "contact_phone": "Contact phone",
}


def employer():
    from core.models import SystemSetting
    s = SystemSetting.objects.filter(key="PAYROLL_EMPLOYER").first()
    v = s.value if s is not None and isinstance(s.value, dict) else {}
    return {k: str(v.get(k, "") or "") for k in EMPLOYER_FIELDS}


# ---------------------------------------------------------------- the three files
def _people(year, month):
    from compensation.models import Payslip
    slips = list(Payslip.objects.select_related("staff__user", "staff__salary").filter(year=year, month=month)
                 .order_by("staff__user__name"))
    if not slips:
        raise BusinessError("no_payroll", "Run payroll for that month first")
    if any(p.published_at is None for p in slips):
        raise BusinessError("not_published", "Publish the payslips first, so the files match what staff were paid")
    return slips


def _ident(sal):
    from core import crypto
    num = ""
    if sal is not None and sal.id_number_enc:
        try:
            num = crypto.decrypt(sal.id_number_enc)
        except Exception:
            num = ""
    kind = getattr(sal, "id_type", "NRIC") or "NRIC"
    return kind, num


def epf_form_a(year, month):
    """KWSP contribution month = the month after the wages."""
    emp = employer()
    cy, cm = (year + 1, 1) if month == 12 else (year, month + 1)
    d = _Draft()
    if not emp["epf_no"]:
        d.problem(emp["name"] or "Company", "the EPF employer number is missing (Payroll → Statutory files → Company details).")
    d.line("0", "Company").raw("EPF MTHLY FORM A").name(emp["contact_name"], 40, "contact person") \
        .digits(emp["contact_phone"], 20, "contact phone", True).spaces(22)
    d.line("1", "Company").digits(emp["epf_no"], 19, "EPF employer number").raw(f"{cm:02d}{cy % 100:02d}").raw("  N").spaces(52)
    hash_, by_er, by_ee, n = 0, 0, 0, 0
    for p in _people(year, month):
        s = p.statutory or {}
        er, ee = _sen(s.get("epf_employer")), _sen(s.get("epf_employee"))
        if not (er or ee):
            continue
        sal = getattr(p.staff, "salary", None)
        nm = p.staff.user.name
        kind, num = _ident(sal)
        epf_no = getattr(sal, "epf_no", "") or ""
        if not re.search(r"\d", epf_no) and not (kind == "NRIC" and letters(num)):
            d.problem(nm, "the EPF member number and the MyKad number are both missing.")
        d.line("2", nm).digits(epf_no, 8, "EPF member number").spaces(1).ic(num if kind == "NRIC" else "", "0").spaces(3) \
            .name(nm, 34).ringgit(er, 13, "employer's share").ringgit(ee, 13, "employee's share") \
            .raw(_staff_no(d, nm, p.staff.user.staff_code)).sen(_sen(s.get("epf_wages")) // 100, 13, "wages")
        hash_ += int(re.sub(r"\D+", "", epf_no) or 0)
        by_er += er
        by_ee += ee
        n += 1
    d.line("3", "Company").digits(str(hash_), 13, "total of the EPF numbers").digits(str(n), 5, "number of people") \
        .digits(str(by_er // 100), 15, "employer total").digits(str(by_ee // 100), 15, "employee total").spaces(46)
    return d.file(f"EPFORMA_{cm:02d}{cy}.txt", by_er + by_ee, n)


def _staff_no(d, subject, code):
    v = letters(code)
    if len(v) > 10:
        d.problem(subject, "the staff number is longer than 10 characters.")
    return v.rjust(10, "0") if v else " " * 10


def perkeso(year, month):
    emp = employer()
    d = _Draft()
    if not emp["socso_code"]:
        d.problem(emp["name"] or "Company", "the PERKESO employer code is missing (Payroll → Statutory files → Company details).")
    total, n = 0, 0
    for p in _people(year, month):
        s = p.statutory or {}
        amounts = [_sen(s.get(k)) for k in ("socso_employer", "socso_employee", "eis_employer", "eis_employee", "skbbk_employee")]
        if not any(amounts):
            continue
        sal = getattr(p.staff, "salary", None)
        nm = p.staff.user.name
        kind, num = _ident(sal)
        ln = d.line("", nm).code(emp["socso_code"], 12, "PERKESO employer code").code(emp["registration_no"], 20, "SSM number")
        if kind == "NRIC" and letters(num):
            ln.ic(num)
        else:                                   # foreign workers: SOCSO foreign worker no. (SSFW / SSFDW)
            ln.code(getattr(sal, "socso_no", "") or "", 12, "MyKad or SOCSO foreign worker number", True)
        ln.name(nm, 150).raw(f"{month:02d}{year}").spaced_sen(_sen(s.get("socso_wages")), 14, "wages")
        for amt, what in zip(amounts, ("employer's SOCSO", "employee's SOCSO", "employer's EIS", "employee's EIS", "SKBBK")):
            ln.spaced_sen(amt, 6, what)
        ln.spaces(34)
        total += sum(amounts)
        n += 1
    return d.file(f"PERKESO_{month:02d}{year}.txt", total, n)


def pcb(year, month):
    emp = employer()
    d = _Draft()
    slips = [p for p in _people(year, month) if _sen((p.statutory or {}).get("pcb"))]
    number = emp["tax_branch_e_no"] or emp["tax_e_no"]
    amounts = [_sen(p.statutory.get("pcb")) for p in slips]
    if not emp["tax_e_no"]:
        d.problem(emp["name"] or "Company", "the LHDN employer (E) number is missing (Payroll → Statutory files → Company details).")
    d.line("H", "Company").digits(emp["tax_e_no"], 10, "LHDN employer number").digits(number, 10, "LHDN employer number") \
        .raw(f"{year}{month:02d}").digits(str(sum(amounts)), 10, "total PCB").digits(str(len(amounts)), 5, "number of people") \
        .digits("0", 10, "total CP38").digits("0", 5, "number of people")
    for p, amt in zip(slips, amounts):
        sal = getattr(p.staff, "salary", None)
        nm = p.staff.user.name
        kind, num = _ident(sal)
        has_ic = kind == "NRIC" and bool(letters(num))
        country = (getattr(sal, "id_country", "") or "").strip().upper()
        if not has_ic and not letters(num):
            d.problem(nm, "the MyKad number and the passport number are both missing.")
        elif not has_ic and not re.fullmatch(r"[A-Z]{2}", country):
            d.problem(nm, "the passport's country is not a two-letter code (e.g. ID, BD, NP).")
        d.line("D", nm).digits(getattr(sal, "tax_no", "") or "", 11, "income tax number", True).name(nm, 60) \
            .code("", 12, "old IC").ic(num if has_ic else "").code("" if has_ic else num, 12, "passport number") \
            .raw("  " if has_ic else country).sen(amt, 8, "PCB").sen(0, 8, "CP38").code(p.staff.user.staff_code, 10, "staff number")
    name = re.sub(r"\D+", "", number).rjust(10, "0") + f"{month:02d}_{year}.txt"
    return d.file(name, sum(amounts), len(amounts))


FILES = {"epf": epf_form_a, "perkeso": perkeso, "pcb": pcb}


def readiness(year, month):
    """What's missing before the files can be made, per file (shown on the Payroll page)."""
    out = {}
    for key, fn in FILES.items():
        try:
            f = fn(year, month)
            out[key] = {"ok": True, "name": f["name"], "count": f["count"], "total": f"{D(f['total_sen']) / 100:.2f}"}
        except Problems as e:
            out[key] = {"ok": False, "problems": e.problems}
        except BusinessError as e:
            out[key] = {"ok": False, "problems": [e.detail]}
    return out


def month_end(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])
