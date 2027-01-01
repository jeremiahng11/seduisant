"""Group-wide (all outlets) reports from the previous system.

Balances and catalogue (written into the live data, add-and-update, keyed by Membership # / SKU):
  * Customer Listing (.xlsx, sheet "Customer Demographics")        -> clients
  * Inventory Listing by Outlet (CSV)                              -> products + stock
  * Promo Listing by Outlet (CSV)                                  -> packages (with free extras)
  * Pending Service Redemption (.xlsx) + Service Owed to Customer (.xlsx) -> treatment sessions owed
  * Customer Credit Voucher Balance (CSV)                          -> wallet balance

Read-only history (shown on each client; re-importing a report replaces its records):
  Sales Detailed, Payment Detailed, Customer Redemption, Service Activity by Customer, Appointments
  Detailed, Customer Manual Transactions, Cross Outlet Service Redemption, Customer Cross Outlet
  Invoicing, Customer Statement Of Account. Sales Detailed also sets each client's amount outstanding.

Never stored: IC / passport numbers, addresses, race, religion, marital status, income.
"""
import csv
import io
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from core.models import Role, User

DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")
CODE_TOKEN = re.compile(r"^[A-Z]{1,5}\d{2,6}$")
SKU_RE = re.compile(r"^\(\s*([^)]+?)\s*\)\s*(?:-\s*)?(.*?)(?:\s+x\s+\d+)?$")
HIDE = {  # personal data the platform doesn't need (PDPA data minimisation)
    "Identification #", "Identification", "Passport #", "Address 1", "Address 2", "Address 3", "Country", "State",
    "City", "Postcode", "Race", "Religion", "Marital Status", "Income Range Per Year", "Country of Origin",
    "Contact #1", "Contact #2", "Customer Phone", "Email Address", "Email", "Customer", "Customer Name",
    "Membership #", "Approval Code", "Trace No", "Debtor"}
BATCH = 2000

XLSX_KINDS = {
    "customer demographics": "customer_listing",
    "pending service redemption": "pending",
    "service owed to customer": "owed_xlsx",
    "customer redemption": "hist_redemption",
    "service activity by customer": "hist_treatment",
    "appointments detailed": "hist_appointment",
    "sales detailed": "hist_sale",
    "payment detailed": "hist_payment",
    "customer manual transactions": "hist_manual",
    "cross outlet service redemption": "hist_cross_redemption",
    "customer statement of account": "hist_statement",
}
CSV_KINDS = {
    "customer cross outlet invoicing": "hist_cross_invoice",
    "customer cash wallet balance": "cash_wallet",
    "cash wallet sales": "hist_wallet_topup",
    "payment using cash wallet": "hist_wallet_use",
    "customer pending product redemption": "pending_products",
    "customer redemption": "hist_redemption",
    "customer service activity": "hist_treatment",
    "service activity by customer": "hist_treatment",
    "appointments detailed": "hist_appointment",
    "sales detailed": "hist_sale",
    "payment detailed": "hist_payment",
    "customer manual transactions": "hist_manual",
    "cross outlet service redemption": "hist_cross_redemption",
    "promo listing": "promos",
    "customer credit voucher balance": "vouchers",
    "inventory listing": "inventory",
}


# ---------------------------------------------------------------- reading files
def _s(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v.replace("\xa0", " ").strip()
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def xlsx_rows(raw):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for r in wb.worksheets[0].iter_rows(values_only=True):
            yield [_s(v) for v in r]
    finally:
        wb.close()


def detect_xlsx(raw):
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True)
    except Exception:
        return None
    try:
        kind = XLSX_KINDS.get(" ".join(wb.worksheets[0].title.split()).lower())
        if kind:
            return kind
        # Inventory Listing exported to Excel with MIN / NORMAL / MAXIMUM price columns added
        for i, r in enumerate(wb.worksheets[0].iter_rows(max_row=15, values_only=True)):
            heads = {_s(v).upper().replace(" ", "") for v in r}
            if {"PRODUCT", "SKU", "MAXIMUMPRICE"} <= heads:
                return "price_list"
            # Service Listing exported to Excel with MIN PRICE / PRICE (show in system) / SERVICE POINTS added
            if "PRICE(SHOWINSYSTEM)" in heads or "SERCVICEPOINTS" in heads or "SERVICEPOINTS" in heads:
                return "service_prices"
        return None
    finally:
        wb.close()


def report_rows(raw):
    """Rows of a report exported as Excel or as CSV."""
    if raw[:2] == b"PK":
        yield from xlsx_rows(raw)
        return
    for r in _csv_rows(raw):
        yield [_s(v) for v in r]


MONTH_NAMES = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"], start=1)}
PERIOD_RE = re.compile(r"Report from (?:[A-Za-z]+,\s*)?(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})\s+to\s+"
                       r"(?:[A-Za-z]+,\s*)?(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})", re.I)


def report_period(raw):
    """(first day, last day) when the report was exported for a date range; None for 'Report from beginning'."""
    from datetime import date
    for n, r in enumerate(report_rows(raw)):
        for cell in r[:3]:
            m = PERIOD_RE.search(cell or "")
            if m:
                try:
                    d1 = date(int(m.group(3)), MONTH_NAMES[m.group(2).lower()], int(m.group(1)))
                    d2 = date(int(m.group(6)), MONTH_NAMES[m.group(5).lower()], int(m.group(4)))
                except (KeyError, ValueError):
                    return None
                return (d1, d2)
        if n >= 4:
            break
    return None


def require_full(raw, label):
    """Balance reports must cover everything: a date range leaves out sessions used on older packages."""
    p = report_period(raw)
    if p:
        raise ValueError(f"this {label} report only covers {p[0]:%d %b %Y} to {p[1]:%d %b %Y}, so it misses changes to "
                         "older purchases (for example sessions used from a package bought earlier). Export it again "
                         "with the date range set to 'from beginning' and upload that.")


def detect_csv(first_line):
    for prefix, kind in CSV_KINDS.items():
        if first_line.startswith(prefix):
            return kind
    return None


def _csv_rows(raw):
    from sales.legacy import _text
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(_text(raw)))]


def _money(v):
    v = (v or "").replace(",", "").strip()
    if v in ("", "-", "—"):
        return Decimal("0")
    try:
        return Decimal(v.split()[0])
    except (InvalidOperation, IndexError):
        return Decimal("0")


def _blank(v):
    v = (v or "").strip()
    return "" if v in ("-", "—") else v


def _dt(d, t=""):
    d, t = _blank(d), _blank(t)
    try:
        day = datetime.strptime(d, "%d/%m/%Y").date()
    except ValueError:
        return None
    tm = datetime.min.time()
    for fmt in ("%H:%M:%S", "%I:%M %p", "%H:%M", "%I:%M:%S %p"):
        try:
            tm = datetime.strptime(t, fmt).time()
            break
        except ValueError:
            continue
    return timezone.make_aware(datetime.combine(day, tm))


def outlet_code(label):
    """'(SN) SEDUISANT ...' -> 'SN'; 'ZANTIC SDN.BHD (818759-A)' -> 'ZHQ' (the HQ outlet's membership prefix)."""
    label = _blank(label).split("\n")[0]
    if label.upper().startswith("ZANTIC"):
        return "ZHQ"
    m = re.match(r"^\(\s*([^)]+?)\s*\)", label)
    return m.group(1).upper()[:10] if m else ""


def parse_name(s):
    """'(SNL762)LYE EE JING' -> ('SNL762', 'Lye Ee Jing'); 'SHARON CHING ( NG KWEI YU) (KJC181)' ->
    ('KJC181', 'Sharon Ching (Ng Kwei Yu)')."""
    s = (s or "").replace("（", "(").replace("）", ")").replace("`", "").replace("[", "(").replace("]", ")")
    codes, parts = [], []
    for paren, word in re.findall(r"\(\s*([^()]*?)\s*\)|([^\s()]+)", s):
        t = paren if paren else word
        if CODE_TOKEN.match(t):
            codes.append(t)
        elif paren:
            parts.append(f"({t.title()})")
        elif t:
            parts.append(t.title())
    return " ".join(dict.fromkeys(codes))[:40], " ".join(parts)[:150]


def header_client(cell):
    """Customer header cell of the grouped reports -> (membership, name, phone)."""
    lines = cell.split("\n")
    first = lines[0].strip()
    m = re.search(r"[\[(]\s*([^\[\]()]+?)\s*[\])]\s*$", first)
    membership = m.group(1).strip() if m else ""
    name = first[:m.start()].strip() if m else first
    phone = ""
    for line in lines[1:]:
        if line.replace(" ", "").lower().startswith("contact1#"):
            phone = line.split(":", 1)[1].strip() if ":" in line else ""
    return membership, name, phone


def _data(head, row, skip=()):
    out = {}
    for h, v in zip(head, row):
        if h and h not in HIDE and h not in skip and v not in ("", "-", "—"):
            out[h] = v[:200]
    return out


# ---------------------------------------------------------------- clients
class Clients:
    """Finds clients by Membership #, creating the few that aren't in the customer list."""

    def __init__(self, report):
        from people.models import Client
        self.by_mem = dict(Client.objects.exclude(membership_no="").values_list("membership_no", "pk"))
        self.codes = set(Client.objects.values_list("code", flat=True))
        self.report = report
        self.created = []

    def unique_code(self, base):
        code, k = base[:20], 1
        while code in self.codes:
            k += 1
            code = f"{base[:17]}-{k}"
        self.codes.add(code)
        return code

    def get(self, membership, name="", phone=""):
        from people.models import Client
        from sales.legacy import _phone
        membership = _blank(membership)
        if not membership:
            return None
        pk = self.by_mem.get(membership)
        if pk:
            return pk
        legacy_code, clean = parse_name(name)
        phone = _phone(phone)
        login = phone if phone and not User.objects.filter(phone=phone).exists() else f"~{membership}"[:20]
        while User.objects.filter(phone=login).exists():
            login = f"~{membership[:14]}-{len(self.created)}"
        u = User.objects.create_user(login, name=clean or "Client", role=Role.CLIENT)
        c = Client.objects.create(user=u, code=self.unique_code(membership), membership_no=membership[:30],
                                  legacy_code=legacy_code, contact_phone=phone if login != phone else "")
        self.by_mem[membership] = c.pk
        self.created.append(membership)
        return c.pk

    def note(self):
        if self.created:
            self.report["notes"].append(
                f"{len(self.created)} clients weren't in the customer list and were added from this report: "
                + ", ".join(self.created[:50]) + (" …" if len(self.created) > 50 else ""))
            self.report["summary"]["clients_added"] = len(self.created)


# ---------------------------------------------------------------- customer listing
def import_customer_listing(raw, by, report):
    from people.models import Client
    from sales.legacy import _outlet, _phone
    rows = xlsx_rows(raw)
    head = next(rows)
    ix = {}
    for i, h in enumerate(head):
        ix.setdefault(h, i)
    for need in ("Customer", "Membership #", "Contact #1", "Outlet"):
        if need not in ix:
            raise ValueError(f"the '{need}' column is missing. Export the Customer Listing report again.")

    def cell(r, name):
        i = ix.get(name)
        return r[i] if i is not None and i < len(r) else ""

    def col(r, name):
        return r.get(name, "")

    keep = ("Date", "Time", "Last Visit Date", "Last Visit Time", "Customer", "Contact #1", "Email", "Consultant",
            "Outlet", "Birth Date", "Gender", "Promotional Notifications", "VIP", "Deceased")
    data = {}
    dupes = []
    for r in rows:
        mem = _blank(cell(r, "Membership #"))
        if not mem:
            continue
        if mem in data:
            dupes.append(mem)
        data[mem] = {k: cell(r, k) for k in keep}      # only what's used: keeps memory low
    ordered = sorted(data.items(), key=lambda kv: _dt(col(kv[1], "Date"), col(kv[1], "Time")) or timezone.now())

    existing = {c.membership_no: c for c in Client.objects.select_related("user").exclude(membership_no="").only(
        "id", "membership_no", "contact_phone", "tier", "user", *[f for f in (
            "legacy_code", "home_outlet", "legacy_consultant", "legacy_created_at", "legacy_last_visit", "gender",
            "date_of_birth", "marketing_consent")], "user__id", "user__name", "user__email", "user__phone",
        "user__is_active")}
    taken = dict(User.objects.values_list("phone", "pk"))
    codes = set(Client.objects.values_list("code", flat=True))
    outlets = {}
    new_users, new_clients, upd_clients, upd_users, shared = [], [], [], [], []
    vip = deceased = 0
    fields = ["legacy_code", "home_outlet", "legacy_consultant", "legacy_created_at", "legacy_last_visit", "gender",
              "date_of_birth", "marketing_consent", "contact_phone", "tier"]
    for mem, r in ordered:
        legacy_code, name = parse_name(col(r, "Customer"))
        phone = _phone(col(r, "Contact #1"))
        oc = col(r, "Outlet")
        if oc not in outlets:
            outlets[oc] = _outlet(oc, report)
        dob = _dt(col(r, "Birth Date"))
        values = dict(
            legacy_code=legacy_code, home_outlet=outlets[oc], legacy_consultant=_blank(col(r, "Consultant"))[:80],
            legacy_created_at=_dt(col(r, "Date"), col(r, "Time")),
            legacy_last_visit=_dt(col(r, "Last Visit Date"), col(r, "Last Visit Time")),
            gender=_blank(col(r, "Gender"))[:10],
            date_of_birth=dob.date() if dob and dob.year > 1900 and dob.date().isoformat() != "1970-01-01" else None,
            marketing_consent=col(r, "Promotional Notifications").lower() == "yes")
        is_vip = col(r, "VIP").lower() == "yes"
        vip += is_vip
        is_dead = col(r, "Deceased").lower() == "yes"
        deceased += is_dead
        email = _blank(col(r, "Email")).lower()[:254]
        c = existing.get(mem)
        if c:
            u = c.user
            login_ok = phone and (taken.get(phone) in (None, u.pk))
            if u.phone.startswith("~") and login_ok:
                taken.pop(u.phone, None)
                u.phone = phone
                taken[phone] = u.pk
            values["contact_phone"] = "" if (phone and u.phone == phone) else (phone or c.contact_phone)
            values["tier"] = "VIP" if is_vip else c.tier
            cmp = [f + "_id" if f == "home_outlet" else f for f in fields]
            before_c = [getattr(c, k) for k in cmp]
            before_u = (u.name, u.email, u.phone, u.is_active)
            for k, v in values.items():
                setattr(c, k, v)
            u.name, u.email = name or u.name, email or u.email
            if is_dead:
                u.is_active = False
            if [getattr(c, k) for k in cmp] != before_c:      # only write what changed
                upd_clients.append(c)
            if (u.name, u.email, u.phone, u.is_active) != before_u:
                upd_users.append(u)
            report["updated"] += 1
        else:
            if phone and phone not in taken:
                login = phone
            else:
                if phone:
                    shared.append(f"{mem} ({phone})")
                login = f"~{mem}"[:20]
                while login in taken:
                    login = f"~{mem[:14]}-{len(new_users)}"
            taken[login] = -1
            u = User(phone=login, name=name or "Client", role=Role.CLIENT, email=email, is_active=not is_dead)
            u.set_unusable_password()
            code, k = mem[:20], 1
            while code in codes:
                k += 1
                code = f"{mem[:17]}-{k}"
            codes.add(code)
            values["contact_phone"] = phone if login != phone else ""
            values["tier"] = "VIP" if is_vip else "Member"
            new_users.append(u)
            new_clients.append(Client(code=code, membership_no=mem[:30], **values))
            report["created"] += 1
    User.objects.bulk_create(new_users, batch_size=BATCH)
    for u, c in zip(new_users, new_clients):
        c.user = u
    Client.objects.bulk_create(new_clients, batch_size=BATCH)
    Client.objects.bulk_update(upd_clients, fields, batch_size=300)
    User.objects.bulk_update(upd_users, ["name", "email", "phone", "is_active"], batch_size=300)
    per_outlet = Counter(outlet_code(col(r, "Outlet")) for r in data.values())
    report["summary"] = {"clients_in_file": len(data), "new": report["created"], "updated": report["updated"],
                         "vip": vip, "per_outlet": dict(per_outlet.most_common())}
    report["audit"] = {"created": [c.membership_no for c in new_clients], "changed": [c.membership_no for c in upd_clients]}
    if shared:
        report["notes"].append(f"{len(shared)} clients share a mobile number with someone already registered. They're "
                               "saved with the number on their profile but can't sign in to the app until they have "
                               "their own number: " + "; ".join(shared[:100]) + (" …" if len(shared) > 100 else ""))
    if dupes:
        report["notes"].append(f"{len(dupes)} membership numbers appear twice in the file; the later row was used: "
                               + ", ".join(dupes))
    if deceased:
        report["notes"].append(f"{deceased} clients are marked deceased; their accounts were switched off.")


# ---------------------------------------------------------------- inventory
def import_inventory(raw, by, report):
    from catalog.models import Product, Stock
    from sales.legacy import OUTLET_RE, _outlet
    rows = _csv_rows(raw)
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Product" and "SKU" in r), None)
    if hi is None:
        raise ValueError("couldn't find the 'Product' header row. Export the Inventory Listing report again as CSV.")
    head = rows[hi]
    ix = {}
    for i, h in enumerate(head):
        ix.setdefault(h, i)

    def col(r, name):
        i = ix.get(name)
        return r[i] if i is not None and i < len(r) else ""

    outlet, stocked, value = None, 0, Decimal("0")
    for r in rows[hi + 1:]:
        if not r or not r[0]:
            continue
        sku = _blank(col(r, "SKU")).upper()[:30]
        if not sku or sku == "TOTAL":
            if OUTLET_RE.match(r[0]):
                outlet = _outlet(r[0], report)
            continue
        if r[0] == "Total":
            continue
        price = _money(col(r, "Selling Price"))
        cat = _blank(col(r, "Category")).upper()
        p = Product.objects.filter(sku=sku).first()
        if p is None:
            p = Product.objects.create(sku=sku, name=r[0][:120], brand=_blank(col(r, "Brand"))[:80], normal_price=price,
                                       min_price=price, max_price=price, is_backbar=cat == "CABIN",
                                       sold_in_eshop=False, is_active=col(r, "Enabled?").lower() != "no",
                                       barcode=_blank(col(r, "Barcode"))[:40])
            report["created"] += 1
        else:
            p.name, p.brand = r[0][:120], _blank(col(r, "Brand"))[:80] or p.brand
            p.normal_price = price
            p.min_price, p.max_price = min(p.min_price, price), max(p.max_price, price)
            p.is_backbar = cat == "CABIN"
            p.save()
            report["updated"] += 1
        if outlet:
            p.outlets.add(outlet)
            qty = int(_money(col(r, "Stock Remaining")))
            Stock.objects.update_or_create(product=p, outlet=outlet, defaults={"quantity": qty})
            stocked += qty
            value += _money(col(r, "Stock Value"))
    report["summary"] = {"products": report["created"] + report["updated"], "units_in_stock": stocked,
                         "stock_value": str(value)}
    report["notes"].append("Free gifts and cabin (back-bar) products came in too. Products aren't shown in the app "
                           "shop until you switch them on in Services & Pricing.")


# ---------------------------------------------------------------- product price list (.xlsx)
def import_price_list(raw, by, report):
    """Inventory Listing (.xlsx) with MIN PRICE / NORMAL SELLING PRICE / MAXIMUM PRICE columns.
    Updates products by SKU (creates missing ones). CANCEL switches a product off. Stock and outlets are untouched."""
    from catalog.models import Product
    rows = list(xlsx_rows(raw))
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Product" and "SKU" in r), None)
    if hi is None:
        raise ValueError("couldn't find the 'Product' / 'SKU' header row.")
    ix = {}
    for i, h in enumerate(rows[hi]):
        ix.setdefault(h.upper(), i)

    def col(r, name):
        i = ix.get(name.upper())
        return r[i] if i is not None and i < len(r) else ""

    def price(v):
        v = _blank(v)
        if not v or v.upper() == "CANCEL":
            return None
        try:
            return Decimal(v.replace(",", "")).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None

    cancelled, no_price, fixed, made_new = [], [], [], []
    for r in rows[hi + 1:]:
        if not r or not r[0] or r[0] == "Total":
            continue
        sku = _blank(col(r, "SKU")).upper()[:30]
        if not sku:
            continue
        p = Product.objects.filter(sku=sku).first()
        marks = [_blank(col(r, c)).upper() for c in ("MIN PRICE", "NORMAL SELLING PRICE", "MAXIMUM PRICE")]
        if "CANCEL" in marks:
            if p and (p.is_active or p.sold_in_eshop):
                p.is_active, p.sold_in_eshop = False, False
                p.save(update_fields=["is_active", "sold_in_eshop"])
                report["updated"] += 1
            else:
                report["skipped"] += 1
            cancelled.append(sku)
            continue
        lo, normal, hi_ = price(col(r, "MIN PRICE")), price(col(r, "NORMAL SELLING PRICE")), price(col(r, "MAXIMUM PRICE"))
        if normal is None:
            normal = price(col(r, "Selling Price"))
        if normal is None and lo is None and hi_ is None:
            normal = None
        else:
            normal = normal if normal is not None else (hi_ if hi_ is not None else lo)
            lo = lo if lo is not None else normal
            hi_ = hi_ if hi_ is not None else normal
            if not (lo <= normal <= hi_):
                fixed.append(sku)
                lo, hi_ = min(lo, normal, hi_), max(lo, normal, hi_)
        cat = _blank(col(r, "Category")).upper()
        active = col(r, "Enabled?").lower() != "no"
        fields = {"name": r[0][:120], "brand": _blank(col(r, "Brand"))[:80], "is_backbar": cat == "CABIN",
                  "is_active": active}
        bc = _blank(col(r, "Barcode"))[:40]
        if bc:
            fields["barcode"] = bc
        if normal is not None:
            fields.update(min_price=lo, normal_price=normal, max_price=hi_)
        if cat != "FREE GIFT" and (fields.get("max_price") if normal is not None else (p.max_price if p else 0)) in (None, 0):
            no_price.append(sku)
        if p is None:
            p = Product(sku=sku, sold_in_eshop=False, min_price=Decimal("0"), normal_price=Decimal("0"),
                        max_price=Decimal("0"))
            for k, v in fields.items():
                setattr(p, k, v)
            p.save()
            report["created"] += 1
            made_new.append(sku)
        else:
            for k, v in fields.items():
                setattr(p, k, v)
            p.save()
            report["updated"] += 1
    report["summary"] = {"products": report["created"] + report["updated"], "cancelled_switched_off": len(cancelled),
                         "new": len(made_new)}
    if cancelled:
        report["notes"].append(f"{len(cancelled)} marked CANCEL were switched off: " + ", ".join(cancelled))
    if no_price:
        report["notes"].append(f"{len(no_price)} have no price in the file and were left at RM 0 (not shown in the app, "
                               f"can't be invoiced until priced): " + ", ".join(no_price))
    if fixed:
        report["notes"].append(f"{len(fixed)} had minimum / normal / maximum out of order; the lowest was used as "
                               f"minimum and the highest as maximum: " + ", ".join(fixed))
    if made_new:
        report["notes"].append(f"{len(made_new)} new products were added (sold at all outlets, not in the app shop "
                               f"until switched on): " + ", ".join(made_new))


# ---------------------------------------------------------------- service price list (.xlsx)
def import_service_prices(raw, by, report):
    """Service Listing (.xlsx) with MIN PRICE / PRICE (show in system) / SERVICE POINTS columns added.
    Updates services by SKU (adds missing ones): minimum = MIN PRICE, normal and maximum = PRICE (show in system);
    service points 0.025 = 2.5% of the price, 'RM4' = RM 4 per treatment; 'FIX PRICE NO DISCOUNT' = no discount;
    CANCEL switches the service off."""
    from catalog.models import Category, Service
    from sales.legacy import DURATION_RE, NOT_BOOKABLE
    rows = list(xlsx_rows(raw))
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Service" and "SKU" in r), None)
    if hi is None:
        raise ValueError("couldn't find the 'Service' / 'SKU' header row.")
    ix = {}
    for r in rows[max(hi - 2, 0):hi + 1]:            # the added price columns sit on the row above the header
        for i, h in enumerate(r):
            if h:
                ix.setdefault(h.upper().replace(" ", ""), i)

    def col(r, *names):
        for n in names:
            i = ix.get(n.upper().replace(" ", ""))
            if i is not None and i < len(r):
                return r[i]
        return ""

    def num(v):
        v = _blank(v).replace(",", "")
        if not v or v.upper() in ("FOC", "CANCEL"):
            return None
        try:
            return Decimal(v).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None

    cancelled, swapped, fixed, pct_n, rm_n, made, seen, dup = [], [], [], 0, 0, [], set(), []
    for r in rows[hi + 1:]:
        if not r or not r[0]:
            continue
        sku = _blank(col(r, "SKU")).upper()[:30]
        if not sku:
            continue
        name = " ".join(r[0].split())
        typ = _blank(col(r, "Type")).upper()
        is_foc = typ in ("FOC", "-", "") or sku.endswith("-F")
        mn, price = num(col(r, "MIN PRICE")), num(col(r, "PRICE(show in system)"))
        sp_raw = _blank(col(r, "SERCVICE POINTS", "SERVICE POINTS")).upper().replace(" ", "")
        svc = Service.objects.filter(sku=sku).first()
        i0 = ix.get("MINPRICE", 19)
        marks = {_blank(x).upper() for x in r[i0:i0 + 4]}
        if "CANCEL" in marks:
            if svc and svc.is_active:
                svc.is_active = False
                svc.save(update_fields=["is_active"])
                report["updated"] += 1
            else:
                report["skipped"] += 1
            cancelled.append(sku)
            continue
        if sku in seen:
            dup.append(sku)
        seen.add(sku)
        fields = {"name": (name + (" (FOC)" if is_foc and "FOC" not in name.upper() else ""))[:120]}
        if price is not None or mn is not None:
            lo, top = (mn if mn is not None else price), (price if price is not None else mn)
            if lo > top:
                swapped.append(sku)
                lo, top = top, lo
            fields.update(min_price=lo, normal_price=top, max_price=top)
        if sp_raw:
            if sp_raw.startswith("RM"):
                try:
                    fields.update(service_points=Decimal(sp_raw[2:]), service_points_mode="RM")
                    rm_n += 1
                except InvalidOperation:
                    report["problems"].append(f"{sku}: service points '{sp_raw}' isn't a number")
            else:
                try:
                    v = Decimal(sp_raw.rstrip("%"))
                    pct = v if sp_raw.endswith("%") or v >= 1 else v * 100      # 0.025 → 2.5%
                    fields.update(service_points=pct.quantize(Decimal("0.01")), service_points_mode="PCT")
                    pct_n += 1
                except InvalidOperation:
                    report["problems"].append(f"{sku}: service points '{sp_raw}' isn't a number")
        if any(x in marks for x in ("FIX PRICE NO DISCOUNT", "FIXED PRICE NO DISCOUNT", "NO DISCOUNT")):
            fields["max_discount"] = Decimal("0")
            fixed.append(sku)
        if svc is None:
            cat = Category.objects.get_or_create(name=(_blank(col(r, "Category")).upper() or "OTHER")[:80])[0]
            m = DURATION_RE.search(col(r, "Duration"))
            minutes = max(5, int(m.group(1)) * 60 + int(m.group(2))) if m else 60
            svc = Service(sku=sku, category=cat, duration_min=minutes, normal_price=Decimal("0"), min_price=Decimal("0"),
                          max_price=Decimal("0"), is_active=not is_foc,
                          one_per_client=(typ == "TRIAL" or sku.endswith("-T")) and not is_foc,
                          bookable_in_app=not is_foc and cat.name not in NOT_BOOKABLE)
            for k, v in fields.items():
                setattr(svc, k, v)
            svc.save()
            made.append(sku)
            report["created"] += 1
        else:
            for k, v in fields.items():
                setattr(svc, k, v)
            svc.save()
            report["updated"] += 1
    report["summary"] = {"services": report["created"] + report["updated"], "switched_off": len(cancelled),
                         "points_percent": pct_n, "points_rm": rm_n, "no_discount": len(fixed), "new": len(made)}
    report["notes"].append("Minimum = MIN PRICE; normal and maximum = PRICE (show in system), which is what staff "
                           "invoice at. Service points: decimals (0.025) became % of the price, 'RM4' a fixed RM 4.")
    if cancelled:
        report["notes"].append(f"{len(cancelled)} marked CANCEL were switched off: " + ", ".join(cancelled))
    fixed = list(dict.fromkeys(fixed))
    if fixed:
        report["notes"].append(f"{len(fixed)} are 'fix price, no discount' (staff can't discount them): " + ", ".join(fixed))
    if dup:
        report["notes"].append("These SKUs appear more than once in the file; the last row was used: "
                               + ", ".join(dict.fromkeys(dup)))
    if swapped:
        report["notes"].append(f"{len(swapped)} had MIN PRICE above PRICE; the lower was used as minimum and the higher as "
                               f"the price — please check: " + ", ".join(swapped))
    if made:
        report["notes"].append(f"{len(made)} new services were added (not sold at any outlet until you tick outlets "
                               f"in Services & Pricing): " + ", ".join(made))


# ---------------------------------------------------------------- promo packages
PRM_RE = re.compile(r"^PRM\s+\(([^)]+)\)\s*(?:([\[(])([^\])]+)[\])])?\s*(.*?)(?:\s+-\s+Group\s+(\w+))?\s*$")
ITEM_RE = re.compile(r"^([SP])\s*\((\w)\)\s*\(([^)]+)\)\s*(.*)$")


def import_promos(raw, by, report):
    from catalog.models import Category, Package, PackageExtra, Product, Service
    from sales.legacy import _outlet
    rows = _csv_rows(raw)
    blocks, cur = [], None
    for r in rows:
        if not r or not r[0]:
            continue
        m = PRM_RE.match(r[0])
        if m:
            # '(PRM-111) (ANN241001) PICOLASER PKG' / '(KLPM-009) [KLANN24] FR-01': the first code is unique
            name = f"{m.group(3).strip()} {m.group(4).strip()}" if m.group(2) == "[" else m.group(4).strip()
            cur = {"code": m.group(1).strip(), "name": name.strip() or m.group(1), "group": m.group(5), "rows": []}
            blocks.append(cur)
        elif cur and r[0] != "Total" and len(r) >= 9 and r[4]:
            cur["rows"].append(r)
    other = Category.objects.get_or_create(name="OTHER")[0]
    skipped, made_items = [], []
    for b in blocks:
        sku = (b["code"] + (f"-{b['group']}" if b["group"] else "")).upper()[:30]
        name = b["name"] + (f" (Group {b['group']})" if b["group"] else "")
        first_outlet = b["rows"][0][0] if b["rows"] else None
        items, prices, outlets = [], [], []
        for r in b["rows"]:
            if r[0] not in outlets:
                outlets.append(r[0])
                prices.append(_money(r[1]))
            if r[0] == first_outlet:
                m = ITEM_RE.match(r[4])
                if m:
                    items.append({"kind": m.group(1), "free": m.group(2) == "F", "sku": m.group(3).strip().upper(),
                                  "name": m.group(4).strip(), "qty": int(_money(r[6])) or 1,
                                  "unit": _money(r[7]), "total": _money(r[8]), "price": _money(r[5])})
        services = [i for i in items if i["kind"] == "S"]
        if not services:
            skipped.append(f"{sku} {name}")
            report["skipped"] += 1
            continue
        main = max(services, key=lambda i: (i["total"], not i["free"]))

        def resolve(i):
            model = Service if i["kind"] == "S" else Product
            obj = model.objects.filter(sku=i["sku"][:30]).first()
            if obj is None:
                extra = {"category": other} if model is Service else {"sold_in_eshop": False}
                obj = model.objects.create(sku=i["sku"][:30], name=i["name"][:120], normal_price=i["price"],
                                           min_price=i["price"], max_price=i["price"], is_active=False, **extra)
                made_items.append(f"{obj.sku} {obj.name}")
            return obj
        common = Counter(prices).most_common(1)[0][0] if prices else Decimal("0")
        defaults = dict(name=name[:120], service=resolve(main), sessions=main["qty"], normal_price=common,
                        min_price=min(prices + [common]), max_price=max(prices + [common]))
        pkg, created = Package.objects.update_or_create(sku=sku, defaults=defaults, create_defaults=defaults)
        pkg.outlets.add(*[_outlet(o, report) for o in outlets])
        pkg.extras.all().delete()
        for i in items:
            if i is main:
                continue
            obj = resolve(i)
            PackageExtra.objects.create(package=pkg, quantity=i["qty"], value=i["unit"],
                                        **({"service": obj} if i["kind"] == "S" else {"product": obj}))
        report["created" if created else "updated"] += 1
    report["summary"] = {"packages": report["created"] + report["updated"],
                         "with_free_extras": Package.objects.filter(extras__isnull=False).distinct().count()}
    report["notes"].append("Each promo became a package: the main treatment and its sessions, plus any free treatments "
                           "or gifts that come with it. When a client pays for one, she gets all of them.")
    if skipped:
        report["notes"].append("These promos have no treatment in them and were skipped: " + "; ".join(skipped))
    if made_items:
        report["notes"].append("These items were in promos but not in the menu or product list, so they were added "
                               "switched off: " + "; ".join(made_items))


# ---------------------------------------------------------------- credit vouchers -> wallet
def import_vouchers(raw, by, report):
    from people.models import Client
    rows = _csv_rows(raw)
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Customer" and "Membership #" in r), None)
    if hi is None:
        raise ValueError("couldn't find the 'Customer' header row. Export the Credit Voucher Balance report again.")
    head = rows[hi]
    ix = {h: i for i, h in enumerate(head)}
    clients = Clients(report)
    total = Decimal("0")
    updates = {}
    for r in rows[hi + 1:]:
        if len(r) < len(head) or not _blank(r[ix["Membership #"]]):
            continue
        pk = clients.get(r[ix["Membership #"]], r[ix["Customer"]], r[ix.get("Contact", 2)])
        bal = _money(r[ix["Total Balance To Date"]])
        updates[pk] = bal
        total += bal
    objs = list(Client.objects.filter(pk__in=updates))
    for c in objs:
        c.wallet_balance += updates[c.pk] - c.legacy_voucher_balance   # replaces the earlier voucher amount only,
        c.legacy_voucher_balance = updates[c.pk]                        # keeping spending and manual adjustments
    Client.objects.bulk_update(objs, ["wallet_balance", "legacy_voucher_balance"], batch_size=BATCH)
    report["updated"] = len(objs)
    report["summary"] = {"clients_with_credit": sum(1 for v in updates.values() if v > 0), "total_balance": str(total)}
    clients.note()
    report["notes"].append("Each listed client's credit voucher balance was set to her balance in the old system; her wallet "
                           "moved by the difference, so spending and manual adjustments are kept. Expired credit wasn't carried over.")
    p = report_period(raw)
    if p:
        report["notes"].append(f"This report covers {p[0]:%d %b} to {p[1]:%d %b %Y}: only the {len(objs)} clients in it "
                               "were updated; everyone else keeps her current wallet.")


def import_cash_wallet(raw, by, report):
    """Customer Cash Wallet Balance -> added to the client's wallet, next to her credit voucher balance."""
    from people.models import Client
    rows = _csv_rows(raw)
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Customer" and "Membership #" in r), None)
    if hi is None:
        raise ValueError("couldn't find the 'Customer' header row. Export the Cash Wallet Balance report again.")
    ix = {h: i for i, h in enumerate(rows[hi])}
    clients, updates, total = Clients(report), {}, Decimal("0")
    for r in rows[hi + 1:]:
        if len(r) <= ix["Cash Wallet Balance"] or not _blank(r[ix["Membership #"]]):
            continue
        pk = clients.get(r[ix["Membership #"]], r[ix["Customer"]], r[ix.get("Contact #1", 2)])
        if pk is None:
            continue
        bal = _money(r[ix["Cash Wallet Balance"]])
        updates[pk] = bal
        total += bal
    objs = list(Client.objects.filter(pk__in=updates))
    for c in objs:
        c.wallet_balance += updates[c.pk] - c.legacy_cash_wallet     # re-importing replaces the earlier amount
        c.legacy_cash_wallet = updates[c.pk]
    Client.objects.bulk_update(objs, ["wallet_balance", "legacy_cash_wallet"], batch_size=BATCH)
    report["updated"] = len(objs)
    report["summary"] = {"clients": len(objs), "total_balance": str(total)}
    clients.note()
    report["notes"].append("The cash wallet balance was added to each listed client's wallet, on top of her credit "
                           "voucher balance. Other clients' wallets weren't changed.")


def import_pending_products(raw, by, report):
    require_full(raw, "Pending Product Redemption")
    raise ValueError("products still to be collected are imported from the 'Product Owed to Customer' report "
                     "(exported from beginning). Upload that report instead of this one.")


# ---------------------------------------------------------------- treatment sessions owed
def _sku_name(v):
    m = SKU_RE.match(_blank(v))
    return (m.group(1).strip().upper(), m.group(2).strip()) if m else ("", _blank(v))


def import_balances(owed_raw, pending_raw, by, report):
    """Sessions still owed to each client. Pending Service Redemption lists every line with sessions left;
    Service Owed to Customer says how many of them the client has paid for. The rest are kept locked until she pays."""
    from bookings.models import AppointmentItem
    from catalog.models import Category, Service
    from people.models import PackageBalance, SessionLedger
    from sales.legacy import _outlet
    used = SessionLedger.objects.filter(balance__source="migration").exclude(kind__in=["PURCHASE", "ADJUST"]).exists() \
        or AppointmentItem.objects.filter(package_balance__source="migration").exists()
    if used:
        raise ValueError("Sessions from the migrated packages have already been booked or used in the new system, so "
                         "the balances can't be imported again over them. Contact Rudra Tech.")
    PackageBalance.objects.filter(source="migration").delete()
    clients = Clients(report)

    owed, owed_meta, owed_total = defaultdict(Decimal), {}, None
    if owed_raw is not None:
        rows = xlsx_rows(owed_raw)
        head = next(rows)
        member = (None, "", "")
        for r in rows:
            a = r[0] if r else ""
            if not a:
                continue
            if "\n" in a or "Contact 1#" in a:
                member = header_client(a)
                continue
            if a == "Total":
                continue
            if a == "Grand Total":
                owed_total = int(_money(r[6]))
                continue
            sku, sname = _sku_name(r[4])
            key = (a, sku)
            owed[key] += _money(r[6])
            meta = owed_meta.setdefault(key, {"member": member, "outlet": r[3], "date": r[1], "time": r[2],
                                              "name": sname, "promo": _blank(r[5]), "value": Decimal("0"),
                                              "owing": Decimal("0")})
            meta["value"] += _money(r[7])
            meta["owing"] += _money(r[8])

    lines, pending_total = {}, None
    if pending_raw is not None:
        rows = xlsx_rows(pending_raw)
        head = next(rows)
        ix = {h: i for i, h in enumerate(head)}
        for r in rows:
            if not r or not r[0]:
                continue
            if r[0] == "Total":
                pending_total = int(_money(r[ix["Balance"]]))
                continue
            bal = int(_money(r[ix["Balance"]]))
            if bal <= 0:
                continue
            sku, sname = _sku_name(r[ix["Service Name"]])
            key = (r[ix["Membership #"]], r[ix["SO #"]], sku, _blank(r[ix["Promo"]]))
            ln = lines.setdefault(key, {"so": r[ix["SO #"]], "sku": sku, "name": sname, "member": (
                r[ix["Membership #"]], r[ix["Customer"]], r[ix["Contact #1"]]), "outlet": r[ix["Outlet"]],
                "date": r[ix["Date"]], "time": r[ix["Time"]], "promo": _blank(r[ix["Promo"]]), "balance": 0,
                "value": Decimal("0"), "owing": Decimal("0"), "type": r[ix["Type"]]})
            ln["balance"] += bal
            ln["value"] += _money(r[ix["Company Owing"]])
            ln["owing"] += _money(r[ix["Customer Owing"]])
    else:  # only the Service Owed report: every owed session is available
        for (so, sku), qty in owed.items():
            m = owed_meta[(so, sku)]
            lines[(m["member"][0], so, sku, m["promo"])] = {
                "so": so, "sku": sku, "name": m["name"], "member": m["member"], "outlet": m["outlet"],
                "date": m["date"], "time": m["time"], "promo": m["promo"], "balance": int(qty), "value": m["value"],
                "owing": m["owing"], "type": ""}

    # how many of each line's sessions can be used now
    by_key = defaultdict(list)
    for ln in lines.values():
        by_key[(ln["so"], ln["sku"])].append(ln)
    more_owed = []
    for key, group in by_key.items():
        if owed_raw is not None and key in owed:
            left = int(owed[key])
            for ln in group:
                ln["available"] = min(ln["balance"], left)
                left -= ln["available"]
            if left > 0:      # the owed report says more than the pending report: trust what's owed
                group[-1]["available"] += left
                more_owed.append(f"{key[0]} {key[1]} (+{left})")
            m = owed_meta[key]
            group[0]["value"], group[0]["owing"] = m["value"], max(group[0]["owing"], m["owing"])
            for ln in group[1:]:
                ln["value"] = Decimal("0")
        else:   # not in the owed report: free / fully paid lines are usable, unpaid ones stay locked
            for ln in group:
                ln["available"] = ln["balance"] if ln["owing"] <= 0 else 0
    for key in owed:
        if key not in by_key and pending_raw is not None:      # owed but not listed as pending
            m = owed_meta[key]
            lines[(m["member"][0], key[0], key[1], m["promo"])] = {
                "so": key[0], "sku": key[1], "name": m["name"], "member": m["member"], "outlet": m["outlet"],
                "date": m["date"], "time": m["time"], "promo": m["promo"], "balance": int(owed[key]),
                "available": int(owed[key]), "value": m["value"], "owing": m["owing"], "type": ""}

    services = {s.sku: s for s in Service.objects.all()}
    other = None
    outlets, svc_outlets, new_services = {}, set(), []
    balances = []
    for ln in lines.values():
        svc = services.get(ln["sku"])
        if svc is None:
            other = other or Category.objects.get_or_create(name="OTHER")[0]
            unit = (ln["value"] / ln["balance"]).quantize(Decimal("0.01")) if ln["balance"] else Decimal("0")
            svc = Service.objects.create(sku=(ln["sku"] or f"MIG-{len(new_services) + 1}")[:30], name=ln["name"][:120],
                                         normal_price=unit, min_price=unit, max_price=unit, category=other,
                                         is_active=False, bookable_in_app=False)
            services[svc.sku] = svc
            new_services.append(f"{svc.sku} {svc.name}")
        o = outlets.get(ln["outlet"])
        if o is None:
            o = outlets[ln["outlet"]] = _outlet(ln["outlet"], report)
        svc_outlets.add((svc.pk, o.pk))
        pk = clients.get(*ln["member"])
        if pk is None:
            report["skipped"] += 1
            continue
        avail = max(0, min(ln["available"], 32000))
        locked = max(0, min(ln["balance"] - ln["available"], 32000))
        balances.append(PackageBalance(
            client_id=pk, service=svc, sessions_total=avail + locked, sessions_left=avail, sessions_locked=locked,
            source="migration", value=ln["value"], client_owing=ln["owing"], reference=ln["so"][:40],
            note=ln["promo"][:120], sold_at=_dt(ln["date"], ln["time"])))
    pending_sum = sum(ln["balance"] for ln in lines.values() if ln["type"] != "" or pending_raw is None)
    PackageBalance.objects.bulk_create(balances, batch_size=BATCH)
    SessionLedger.objects.bulk_create(
        [SessionLedger(balance=b, delta=b.sessions_left, kind=SessionLedger.Kind.PURCHASE, by=by)
         for b in balances if b.sessions_left], batch_size=BATCH)
    Through = Service.outlets.through
    Through.objects.bulk_create([Through(service_id=s, outlet_id=o) for s, o in svc_outlets], ignore_conflicts=True)
    report["created"] = len(balances)
    avail = sum(b.sessions_left for b in balances)
    locked = sum(b.sessions_locked for b in balances)
    report["summary"] = {
        "package_lines": len(balances), "clients": len({b.client_id for b in balances}),
        "sessions_available": avail, "sessions_locked_until_paid": locked,
        "value_owed_by_company": str(sum((b.value for b in balances), Decimal("0"))),
        "owed_by_clients": str(sum((b.client_owing for b in balances), Decimal("0")))}
    if pending_total is not None:
        report["summary"]["pending_report_total"] = pending_total
        report["summary"]["matches_pending_report"] = pending_sum == pending_total
    if owed_total is not None:
        report["summary"]["owed_report_total"] = owed_total
    if locked:
        report["notes"].append(f"{locked} sessions belong to packages the client hasn't fully paid for. They're shown "
                               "as locked and can be released once she pays (Clients → package → Adjust).")
    if more_owed:
        report["notes"].append(f"{len(more_owed)} lines show more sessions owed in Service Owed than left in Pending "
                               "Redemption; the Service Owed figure was used. Please check: " + "; ".join(more_owed))
    if new_services:
        report["notes"].append("These treatments weren't in the menu and were added switched off: "
                               + "; ".join(new_services))
    clients.note()


# ---------------------------------------------------------------- history
class Writer:
    def __init__(self, kind, report, raw=None):
        from people.models import LegacyRecord
        self.Model, self.kind, self.report = LegacyRecord, kind, report
        self.preview = report.get("_preview", False)
        self.buf, self.n = [], 0
        self.period = report_period(raw) if raw is not None else None
        if self.period:
            report["notes"].append(f"This report covers {self.period[0]:%d %b %Y} to {self.period[1]:%d %b %Y}: records "
                                   "in those dates were replaced and older history was kept.")
        if not self.preview:
            old = LegacyRecord.objects.filter(kind=kind)
            if self.period:
                old = old.filter(at__date__gte=self.period[0], at__date__lte=self.period[1])
            report["replaced"] = old.delete()[0]
            from django.db.models import Max
            self.max_old = LegacyRecord.objects.aggregate(m=Max("id"))["m"] or 0
        self.outside = set()        # rows dated outside the stated range (some reports include them anyway)

    def add(self, client_id, **kw):
        self.n += 1
        if self.preview:
            if self.n % BATCH == 0:
                from sales.legacy import beat
                beat()
            return
        for f, size in (("reference", 40), ("description", 200), ("staff", 80), ("status", 30), ("outlet", 10)):
            if kw.get(f):
                kw[f] = kw[f][:size]
        at = kw.get("at")
        if self.period and at and not (self.period[0] <= timezone.localtime(at).date() <= self.period[1]):
            self.outside.add((client_id, at, kw.get("reference", "")))
        self.buf.append(self.Model(client_id=client_id, kind=self.kind, **kw))
        if len(self.buf) >= BATCH:
            self.flush()

    def flush(self):
        from sales.legacy import beat
        beat()
        if self.buf:
            self.Model.objects.bulk_create(self.buf)
            self.buf = []

    def done(self, clients, extra=None):
        self.flush()
        if self.outside and not self.preview:     # same rows imported before: keep one copy
            old = self.Model.objects.filter(kind=self.kind, id__lte=self.max_old,
                                            client_id__in={k[0] for k in self.outside},
                                            at__in={k[1] for k in self.outside})
            dup = [o.pk for o in old.only("id", "client_id", "at", "reference")
                   if (o.client_id, o.at, o.reference) in self.outside]
            self.Model.objects.filter(pk__in=dup).delete()
            self.report["replaced"] = self.report.get("replaced", 0) + len(dup)
        self.report["created"] = self.n
        self.report["summary"] = {"records": self.n} | (extra or {})
        if self.report["skipped"]:
            self.report["notes"].append(f"{self.report['skipped']} rows had no membership number (walk-ins or "
                                        "deleted customers) and were left out.")
        clients.note()


def _flat_rows(raw, head_first="Date"):
    """Rows of a flat report (Excel or CSV) with their header, skipping title/summary rows and repeated headers."""
    head = None
    for r in report_rows(raw):
        if not r or not r[0]:
            continue
        if r[0] == head_first and len(r) > 2 and (head is None or r[1] == head[1]):
            head = r
            continue
        if head is not None:
            yield head, r


def _grouped_rows(raw):
    """Rows of a report grouped under a customer header -> (member, head, row). In Excel the header is one cell
    with line breaks; in CSV the name is on its own row and 'Contact 1#: ...' etc. follow on the next rows."""
    head, member = None, None
    for r in report_rows(raw):
        a = r[0] if r else ""
        if not a:
            continue
        if head is None:
            if a == "Date" and len(r) > 2:
                head = r
            continue
        if "\n" in a:
            member = header_client(a)
            continue
        if DATE_RE.match(a):
            if member:
                yield member, head, r
            continue
        if a.replace(" ", "").lower().startswith("contact1#"):
            if member:
                member = (member[0], member[1], a.split(":", 1)[1].strip() if ":" in a else "")
            continue
        if not any(r[1:]) and a not in ("Total", "Grand Total", "Date") and not re.match(r"^[A-Za-z0-9 ]+#?\s*:", a):
            member = header_client(a)


def _ix(head):
    ix = {}
    for i, h in enumerate(head):
        ix.setdefault(h, i)
    return ix


def _get(ix, r, name):
    i = ix.get(name)
    return r[i] if i is not None and i < len(r) else ""


def import_hist_sale(raw, by, report):
    from people.models import Client
    w, clients = Writer("SALE", report, raw), Clients(report)
    totals = defaultdict(lambda: [Decimal("0"), Decimal("0"), Decimal("0")])
    gross = paid = Decimal("0")
    for head, r in _flat_rows(raw):
        if not DATE_RE.match(r[0]):
            continue
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Customer Phone"))
        if pk is None:
            report["skipped"] += 1
            continue
        nett, cancelled, out = _money(g("Nett")), _money(g("Cancelled")), _money(g("Outstanding"))
        t = totals[pk]
        t[0] += nett                    # Nett already has cancellations taken off
        t[1] += _money(g("Payment to Date"))
        t[2] += out
        gross += _money(g("Gross"))
        paid += _money(g("Payment to Date"))
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Outlet")), reference=g("SO #"),
              description=("Sale" + (f" — {_blank(g('Sales Notes'))}" if _blank(g("Sales Notes")) else "")),
              amount=nett, staff=_blank(g("Sales Person")),
              status=("Cancelled" if nett == 0 else "Part cancelled") if cancelled > 0
              else ("Owing" if out > 0 else "Paid"),
              data=_data(head, r, {"Date", "Time", "SO #", "Outlet", "Nett", "Sales Person", "Sales Notes"}))
    owing = sum((t[2] for t in totals.values()), Decimal("0"))
    if w.period and not w.preview:
        from people.models import LegacyRecord
        w.flush()
        if LegacyRecord.objects.filter(kind="SALE", at__date__lt=w.period[0]).exists():
            _sale_totals(totals.keys())     # older sales are still in the history: add them up again
        else:
            report["notes"].append("No earlier sales history is loaded, so clients' total spend and amount owing "
                                   "were left as they were. Import the Sales Detailed report from beginning once.")
    else:
        objs = list(Client.objects.filter(pk__in=totals))
        for c in objs:
            c.legacy_total_sales, c.legacy_total_paid, c.outstanding = totals[c.pk]
        Client.objects.bulk_update(objs, ["legacy_total_sales", "legacy_total_paid", "outstanding"], batch_size=BATCH)
    w.done(clients, {"gross_sales": str(gross), "paid_to_date": str(paid), "outstanding": str(owing),
                     "clients_owing": sum(1 for t in totals.values() if t[2] > 0)})
    if not w.period:
        report["notes"].append("Each client's total spend, total paid and amount still owing were set from this report.")


def _sale_owing(rec):
    """What's still owed on an old sale: the old system's own figure from its latest later payment ("Owing now"),
    else owing when it was exported less payments made on it afterwards."""
    if rec.data.get("Owing now") not in (None, ""):
        return max(_money(rec.data["Owing now"]), Decimal("0"))
    later = sum((Decimal(str(v)) for v in (rec.data.get("Paid later") or {}).values()), Decimal("0"))
    return max(_money(rec.data.get("Outstanding", "")) - later, Decimal("0"))


def _sale_totals(client_ids):
    """Each client's total spend, paid and owing, from all her sales history."""
    from people.models import Client, LegacyRecord
    sums = defaultdict(lambda: [Decimal("0"), Decimal("0"), Decimal("0")])
    for rec in LegacyRecord.objects.filter(kind="SALE", client_id__in=list(client_ids)).only(
            "client_id", "amount", "data").iterator(chunk_size=BATCH):
        t = sums[rec.client_id]
        later = sum((Decimal(str(v)) for v in (rec.data.get("Paid later") or {}).values()), Decimal("0"))
        owing = _sale_owing(rec)
        t[0] += rec.amount or 0
        t[1] += (max((rec.amount or 0) - owing, Decimal("0")) if rec.data.get("Owing now") not in (None, "")
                 else _money(rec.data.get("Payment to Date", "")) + later)
        t[2] += owing
    objs = list(Client.objects.filter(pk__in=list(client_ids)))
    for c in objs:
        c.legacy_total_sales, c.legacy_total_paid, c.outstanding = sums[c.pk]
    Client.objects.bulk_update(objs, ["legacy_total_sales", "legacy_total_paid", "outstanding"], batch_size=BATCH)


def import_hist_payment(raw, by, report):
    w, clients = Writer("PAYMENT", report, raw), Clients(report)
    total = Decimal("0")
    later = defaultdict(dict)   # (client, SO #) -> {invoice #: amount}: instalments paid on sales from before the report
    owing_now = {}              # (client, SO #) -> (when, what the old system says is still owed after its latest payment)
    for head, r in _flat_rows(raw):
        if not DATE_RE.match(r[0]) or len(r) < 3 or not r[1]:     # day subtotal rows have only a date
            continue
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Customer Phone"))
        if pk is None:
            report["skipped"] += 1
            continue
        amt = _money(g("Paid"))
        total += amt
        mode = " ".join(x for x in (_blank(g("Payment Mode")), _blank(g("Payment Type"))) if x) or "Payment"
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Paid Outlet")), reference=g("Invoice #"),
              description=f"{mode} for {g('SO #')}", amount=amt, staff=_blank(g("Created By")),
              data=_data(head, r, {"Date", "Time", "Invoice #", "Paid Outlet", "Paid", "Created By"}))
        so_day = _dt(g("SO Date"))
        if w.period and so_day and so_day.date() < w.period[0] and _blank(g("SO #")):
            k = (pk, g("SO #"))
            later[k][g("Invoice #") or f"row{w.n}"] = str(amt)
            when = _dt(g("Date"), g("Time"))
            if _blank(g("Outstanding")) and (k not in owing_now or (when and when >= owing_now[k][0])):
                owing_now[k] = (when, str(_money(g("Outstanding"))))   # the old system's balance after this payment
    w.done(clients, {"total_paid": str(total)})
    if later and not w.preview:
        _apply_later_payments(later, report, owing_now)


def _apply_later_payments(later, report, owing_now=None):
    """Payments in a date-range report on sales made before it: take them off what those sales still owe.
    Keyed by invoice number, so importing the same report twice doesn't count a payment twice."""
    from people.models import LegacyRecord
    touched, n = set(), 0
    for (pk, so), pays in later.items():
        rec = LegacyRecord.objects.filter(kind="SALE", client_id=pk, reference=so[:40]).first()
        if rec is None:
            continue
        rec.data["Paid later"] = (rec.data.get("Paid later") or {}) | pays
        if owing_now and (pk, so) in owing_now:
            when, left = owing_now[(pk, so)]
            prev = rec.data.get("Owing as of") or ""
            if not prev or (when and when.isoformat() >= prev):
                rec.data["Owing now"], rec.data["Owing as of"] = left, when.isoformat() if when else ""
        rec.save(update_fields=["data"])
        touched.add(pk)
        n += 1
    if touched:
        _sale_totals(touched)
        report["notes"].append(f"{n} older sales were paid off (in full or in part) in these dates; what those "
                               "clients still owe was updated.")


def import_hist_redemption(raw, by, report):
    w, clients = Writer("REDEMPTION", report, raw), Clients(report)
    for member, head, r in _grouped_rows(raw):
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        qty = _money(g("Quantity"))
        if qty == 0 and not _blank(g("Total Price")):
            continue
        pk = clients.get(*member)
        if pk is None:
            report["skipped"] += 1
            continue
        w.add(pk, at=_dt(g("Date"), g("Time")), reference=g("SO #"),
              description=f"({g('Product SKU')}) {g('Product')}", qty=qty, amount=_money(g("Total Price")),
              staff=_blank(g("Processed By")), status=_blank(g("Type")),
              data=_data(head, r, {"Date", "Time", "SO #", "Product SKU", "Product", "Quantity", "Total Price",
                                   "Processed By", "Type"}))
    w.done(clients)


def import_hist_treatment(raw, by, report):
    w, clients = Writer("TREATMENT", report, raw), Clients(report)
    for member, head, r in _grouped_rows(raw):
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(*member)
        if pk is None:
            report["skipped"] += 1
            continue
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Outlet")), description=g("Service Name"),
              amount=sum((_money(x) for x in g("Selling Price").split()), Decimal("0")), staff=_blank(g("Employee Assigned")),
              data=_data(head, r, {"Date", "Time", "Service Name", "Selling Price", "Employee Assigned", "Outlet"}))
    w.done(clients)


def import_hist_appointment(raw, by, report):
    w, clients = Writer("APPOINTMENT", report, raw), Clients(report)
    now = timezone.now()
    upcoming, statuses = 0, Counter()
    for head, r in _flat_rows(raw, "Booking #"):
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        if not _blank(g("Booking #")) or g("Booking #") == "Booking #":
            continue
        pk = clients.get(g("Membership #"), g("Customer Name"), g("Contact #1"))
        if pk is None:
            report["skipped"] += 1
            continue
        at = _dt(g("Appointment Date"), g("Appointment Time"))
        status = _blank(g("Status"))
        statuses[status] += 1
        if at and at >= now and status.lower() not in ("cancelled", "no show"):
            upcoming += 1
        what = _blank(g("Service")) or _blank(g("Product"))
        sku = _blank(g("SKU")) or _blank(g("Product SKU"))
        w.add(pk, at=at, outlet=outlet_code(g("Outlet")), reference=g("Booking #"),
              description=(f"({sku}) {what}" if sku else what) or "Appointment", amount=_money(g("Value")),
              staff=_blank(g("Assigned Employee")), status=status,
              data=_data(head, r, {"Booking #", "Appointment Date", "Appointment Time", "Outlet", "Service", "SKU",
                                   "Value", "Assigned Employee", "Status", "Customer Type", "Customer Source",
                                   "External Code"}))
    w.done(clients, {"upcoming": upcoming, "by_status": dict(statuses.most_common())})
    if upcoming:
        report["notes"].append(f"{upcoming} appointments are still to come. They're listed under 'Bookings from the "
                               "old system' on the Bookings page; book them again in the new calendar.")


def import_hist_manual(raw, by, report):
    w, clients = Writer("MANUAL", report, raw), Clients(report)
    for head, r in _flat_rows(raw):
        if not DATE_RE.match(r[0]):
            continue
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Contact #1"))
        if pk is None:
            report["skipped"] += 1
            continue
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Outlet")), reference=g("MT #"),
              description=g("Item/Service"), qty=_money(g("Qty")), amount=_money(g("Price")),
              staff=_blank(g("Processed By")), status=_blank(g("Type")),
              data=_data(head, r, {"Date", "Time", "MT #", "Outlet", "Item/Service", "Qty", "Price", "Processed By",
                                   "Type"}))
    w.done(clients)


def import_hist_cross_redemption(raw, by, report):
    w, clients = Writer("CROSS_REDEMPTION", report, raw), Clients(report)
    for head, r in _flat_rows(raw):
        if not DATE_RE.match(r[0]):
            continue
        ix = _ix(head)
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Contact #1"))
        if pk is None:
            report["skipped"] += 1
            continue
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Redeemed Outlet")), reference=g("Trans #"),
              description=g("Service"), amount=_money(g("Total Price")), staff=_blank(g("Service Completed By")),
              data=_data(head, r, {"Date", "Time", "Trans #", "Service", "Total Price", "Service Completed By",
                                   "Consumable Cost Price", "PO/TO Cost Price"}))
    w.done(clients)


def import_hist_cross_invoice(raw, by, report):
    w, clients = Writer("CROSS_INVOICE", report, raw), Clients(report)
    rows = _csv_rows(raw)
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Date"), None)
    if hi is None:
        raise ValueError("couldn't find the 'Date' header row.")
    head = rows[hi]
    ix = _ix(head)
    for r in rows[hi + 1:]:
        if not r or not DATE_RE.match(r[0]):
            continue
        g = lambda k: _get(ix, r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Contact #1"))
        if pk is None:
            continue
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Payment Outlet")), reference=g("Invoice #"),
              description=f"Paid at {outlet_code(g('Payment Outlet')) or g('Payment Outlet')} for {g('Trans #')} "
                          f"bought at {outlet_code(g('Purchased Outlet')) or g('Purchased Outlet')}",
              amount=_money(g("Payments")), staff=_blank(g("Processed By")),
              data=_data(head, r, {"Date", "Time", "Invoice #", "Payments", "Processed By"}))
    w.done(clients)


def import_hist_statement(raw, by, report):
    w, clients = Writer("STATEMENT", report, raw), Clients(report)
    mem = name = phone = ""
    head = None
    for r in xlsx_rows(raw):
        a = r[0] if r else ""
        if a.startswith("Membership #:"):
            mem, head = a.split(":", 1)[1].strip(), None
        elif a.startswith("Debtor:"):
            name = a.split(":", 1)[1].strip()
        elif a.startswith("Contact 1 #:"):
            phone = a.split(":", 1)[1].strip()
        elif a == "Date":
            head = r
        elif head and DATE_RE.match(a):
            pk = clients.get(mem, name, phone)
            if pk is None:
                continue
            debit, credit = _money(r[4]), _money(r[5])
            w.add(pk, at=_dt(r[0], r[1]), reference=r[2], description=r[3], amount=debit - credit,
                  data={"Customer Balance": r[6]} if r[6] else {})
    w.done(clients)


def _dated_rows(raw, must):
    """(header, row) for each dated row of a flat CSV report whose header row starts with 'Date' and has `must`."""
    rows = _csv_rows(raw)
    hi = next((i for i, r in enumerate(rows) if r and r[0] == "Date" and must in r), None)
    if hi is None:
        raise ValueError(f"couldn't find the 'Date' header row (with '{must}'). Export the report again as CSV.")
    for r in rows[hi + 1:]:
        if r and DATE_RE.match(r[0]):
            yield rows[hi], r


def import_hist_wallet_topup(raw, by, report):
    """Cash Wallet Sales: money clients put into their cash wallet. History only — the balance itself comes from
    the Customer Cash Wallet Balance report."""
    w, clients = Writer("WALLET_TOPUP", report, raw), Clients(report)
    total = Decimal("0")
    for head, r in _dated_rows(raw, "Trans #"):
        g = lambda k: _get(_ix(head), r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Customer Phone"))
        if pk is None:
            report["skipped"] += 1
            continue
        nett, cancelled = _money(g("Nett")), _money(g("Cancelled"))
        remark = _blank(g("Remarks"))
        w.add(pk, at=_dt(g("Date"), g("Time")), outlet=outlet_code(g("Outlet")), reference=g("Trans #"),
              description="Cash wallet top-up" + (f" — {remark}" if remark else ""), amount=nett,
              staff=_blank(g("Sales Person")), status="Cancelled" if cancelled and not nett else "",
              data=_data(head, r, {"Date", "Time", "Trans #", "Outlet", "Nett", "Remarks", "Sales Person"}))
        total += nett
    w.done(clients, {"total_topped_up": str(total)})
    report["notes"].append("Kept as history on each client's previous-system record. Her wallet balance comes from the "
                           "Customer Cash Wallet Balance report and wasn't changed.")


def import_hist_wallet_use(raw, by, report):
    """Payment using Cash Wallet: invoices clients paid from their cash wallet. History only."""
    w, clients = Writer("WALLET_USE", report, raw), Clients(report)
    total = Decimal("0")
    for head, r in _dated_rows(raw, "SO #"):
        g = lambda k: _get(_ix(head), r, k)  # noqa: E731
        pk = clients.get(g("Membership #"), g("Customer"), g("Customer Phone"))
        if pk is None:
            report["skipped"] += 1
            continue
        so, iv = g("SO #"), _blank(g("Invoice #"))
        remark = _blank(g("Remarks"))
        amt = _money(g("Nett"))
        w.add(pk, at=_dt(g("Date"), g("Time")), reference=so, description=f"Paid {iv or so} from cash wallet" + (f" — {remark}" if remark not in ("", "0") else ""),
              amount=amt, staff=_blank(g("Sales Person")),
              data=_data(head, r, {"Date", "Time", "SO #", "Nett", "Sales Person", "Remarks"}))
        total += amt
    w.done(clients, {"total_paid_from_wallet": str(total)})
    report["notes"].append("Kept as history on each client's previous-system record (linked to the sale by its SO #). "
                           "Her wallet balance comes from the Customer Cash Wallet Balance report and wasn't changed.")


IMPORTERS = {
    "customer_listing": import_customer_listing, "inventory": import_inventory, "promos": import_promos,
    "price_list": import_price_list, "service_prices": import_service_prices,
    "vouchers": import_vouchers, "hist_sale": import_hist_sale, "hist_payment": import_hist_payment,
    "hist_redemption": import_hist_redemption, "hist_treatment": import_hist_treatment,
    "hist_appointment": import_hist_appointment, "hist_manual": import_hist_manual,
    "hist_cross_redemption": import_hist_cross_redemption, "hist_cross_invoice": import_hist_cross_invoice,
    "hist_statement": import_hist_statement, "cash_wallet": import_cash_wallet,
    "pending_products": import_pending_products,
    "hist_wallet_topup": import_hist_wallet_topup, "hist_wallet_use": import_hist_wallet_use,
}
