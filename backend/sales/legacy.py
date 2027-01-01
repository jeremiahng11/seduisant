"""Import data exported from the previous system (Aoikumo-style reports), as-is.

Supported files (detected from their first line):
  * "Customer Creation" report  -> clients (profile, consultant name, totals, amount owing)
  * "Product Owed to Customer"  -> products clients paid for but haven't collected yet
  * Staff Excel template (.xlsx) -> staff accounts, roles, salaries, leave days (see staff_template.py)

Every import can run as a dry run first: everything is checked and counted, then rolled back.
Re-running an import updates the same records instead of duplicating them.

Deliberately NOT imported: IC / passport numbers, race, religion, marital status. The platform
doesn't need them, and not holding them keeps the client data safer (PDPA data minimisation).
"""
import csv
import io
import re
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.db import DatabaseError, transaction
from django.utils import timezone

from core import audit
from core.models import Outlet, Role, User

CODE_RE = re.compile(r"^[A-Z]{2,4}\d{2,6}$")
PRODUCT_RE = re.compile(r"^\(([^)]+)\)\s*-\s*(.+)$")
OUTLET_RE = re.compile(r"^\(([^)]+)\)\s*(.*)$")


class Rollback(Exception):
    pass


# ---------------------------------------------------------------- helpers
def _text(raw):
    if isinstance(raw, bytes):
        for enc in ("utf-8-sig", "gb18030", "cp1252", "latin-1"):   # gb18030: files re-saved by Excel on a Chinese PC
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
    return raw


def detect(filename, raw):
    from sales.legacy_group import detect_csv, detect_xlsx
    if filename.lower().endswith((".xlsx", ".xlsm")):
        return detect_xlsx(raw) or "staff"
    first = _text(raw).lstrip("\ufeff").splitlines()[0].strip().strip('"').strip(",").strip('"').lower() if raw else ""
    group = detect_csv(first)
    if group:
        return group
    if first.startswith("customer creation"):
        return "customers"
    if first.startswith("product owed"):
        return "products_owed"
    if first.startswith("service listing"):
        return "services"
    if first.startswith("service value owed"):
        return "services_owed"
    return None


def _blank(v):
    v = (v or "").strip()
    return "" if v in ("-", "—") else v


def _money(v):
    v = _blank(v).split("(")[0].replace(",", "").strip()
    try:
        return Decimal(v) if v else Decimal("0")
    except InvalidOperation:
        return Decimal("0")


def _date(v, fmt="%d/%m/%Y"):
    v = _blank(v)
    try:
        return datetime.strptime(v, fmt).date() if v else None
    except ValueError:
        return None


def _phone(v):
    from core.api import normalise_phone
    v = _blank(v)
    if not v:
        return ""
    p = normalise_phone(v)
    return p if 10 <= len(p) <= 16 else ""


def _split_customer(s):
    """'BKS017 SING AI YEN' / 'JAYE TAN BMJ013' -> ('BKS017', 'Sing Ai Yen')"""
    parts = [p.strip("()") for p in _blank(s).split()]
    for i, t in enumerate(parts):
        if CODE_RE.match(t):
            name = " ".join(parts[:i] + parts[i + 1:])
            return t, name.title()
    return "", " ".join(parts).title()


def _is_client_header(r):
    first = r[0].strip()
    return "· Contact #1:" in first or (len(r) > 1 and not any(_blank(x) for x in r[1:]) and not first.startswith("SO/"))


def _client_from_header(first, report):
    """'BKA003 ANG SU YEE (SBK260151) · Contact #1: +60... · ...' -> Client (created if not in the customer list)."""
    from people.models import Client
    head_part = first.split("·")[0].strip()
    membership = ""
    m = re.search(r"\(([^)]+)\)\s*$", head_part)
    if m:
        membership, head_part = m.group(1), head_part[:m.start()].strip()
    code, name = _split_customer(head_part)
    phone = _phone(first.split("Contact #1:")[1].split("·")[0]) if "Contact #1:" in first else ""
    client = (Client.objects.filter(code=code).first() if code else None) or \
             (Client.objects.filter(membership_no=membership).first() if membership else None)
    if client is None:
        login = phone if phone and not User.objects.filter(phone=phone).exists() else f"~{code or membership}"
        u = User.objects.create_user(login, name=name or "Client", role=Role.CLIENT)
        client = Client.objects.create(user=u, code=code or membership[:20], membership_no=membership,
                                       contact_phone=phone if login != phone else "")
        report["notes"].append(f"{code or membership} {name} wasn't in the customer list, so a client record "
                               "was created for them.")
    return client


def _when(d, t):
    d = _date(d)
    try:
        t = datetime.strptime(_blank(t), "%H:%M:%S").time()
    except ValueError:
        t = datetime.min.time()
    return timezone.make_aware(datetime.combine(d, t)) if d else None


def _outlet(label, report):
    """'(BK) SEDUISANT SKIN & BODYLINE SDN BHD' -> Outlet BK (created once if missing)."""
    label = _blank(label).split("\n")[0]
    if label.upper().startswith("ZANTIC"):        # the HQ company; its clients' membership numbers start with ZHQ
        label = "(ZHQ) Zantic Sdn Bhd"
    m = OUTLET_RE.match(label)
    code = (m.group(1).strip() if m else (label[:6] or "HQ")).upper()[:10]
    o = _OUTLETS.get(code) or Outlet.objects.filter(code=code).first()
    if o is None:
        o = Outlet.objects.create(code=code, name=f"Séduisant {code}", address=(m.group(2).title() if m else ""),
                                  visible_in_app=False)
        report["notes"].append(f"Created outlet {code} (\"{o.name}\"). Add its address, hours and GPS in Outlets, "
                               "then switch on 'Shown in the client app'.")
    _OUTLETS[code] = o
    return o


_OUTLETS = {}   # per-import cache, cleared by run_many


def _rows_after_header(text, first_col):
    rows = list(csv.reader(io.StringIO(_text(text))))
    for i, r in enumerate(rows):
        if r and r[0].strip().lstrip("\ufeff") == first_col:
            return r, rows[i + 1:]
    raise ValueError(f"Couldn't find the '{first_col}' header row. Export the report again as CSV.")


def _report(kind):
    return {"kind": kind, "created": 0, "updated": 0, "skipped": 0, "problems": [], "notes": [], "summary": {}}


ORDER = ["customers", "customer_listing", "services", "inventory", "price_list", "service_prices", "promos", "products_owed", "services_owed",
         "balances", "vouchers", "cash_wallet", "pending_products", "hist_sale", "hist_payment", "hist_redemption", "hist_treatment", "hist_appointment",
         "hist_manual", "hist_cross_redemption", "hist_cross_invoice", "hist_statement", "hist_wallet_topup", "hist_wallet_use", "staff"]
LABEL = {"customers": "Customer Creation", "services": "Service Listing", "products_owed": "Product Owed to Customer",
         "services_owed": "Service Value Owed to Customer", "staff": "Staff template",
         "customer_listing": "Customer Listing (all outlets)", "inventory": "Inventory Listing",
         "price_list": "Product price list (min / normal / maximum)",
         "service_prices": "Service price list (min / price / service points)",
         "promos": "Promo Listing (packages)", "balances": "Treatment sessions owed (Pending Redemption + Service Owed)",
         "pending": "Pending Service Redemption", "owed_xlsx": "Service Owed to Customer",
         "vouchers": "Credit Voucher Balance (wallets)", "cash_wallet": "Cash Wallet Balance (wallets)",
         "pending_products": "Pending Product Redemption", "hist_sale": "Sales Detailed (history)",
         "hist_payment": "Payment Detailed (history)", "hist_redemption": "Customer Redemption (history)",
         "hist_treatment": "Service Activity by Customer (history)", "hist_appointment": "Appointments Detailed (history)",
         "hist_manual": "Customer Manual Transactions (history)",
         "hist_cross_redemption": "Cross Outlet Service Redemption (history)",
         "hist_cross_invoice": "Customer Cross Outlet Invoicing (history)",
         "hist_statement": "Customer Statement Of Account (history)",
         "hist_wallet_topup": "Cash Wallet Sales (history)", "hist_wallet_use": "Payment using Cash Wallet (history)"}


_BEAT = [None]      # set by run_many: lets long steps report they're still alive


def beat():
    if _BEAT[0]:
        _BEAT[0]()


def _load(raw):
    """Files can be passed as bytes or as a function that fetches them, so only one big file is in memory at a time."""
    return raw() if callable(raw) else raw


def run_many(files, by, dry_run=True, progress=None):
    """Import several files together, in the right order, all-or-nothing.
    files: [(filename, raw)]. A preview (dry_run) runs every file against the earlier ones, then undoes everything
    (history reports are only read and counted in a preview, which keeps it quick)."""
    progress = progress or (lambda text: None)
    _BEAT[0] = lambda: progress(None)
    _OUTLETS.clear()
    detected = []
    for i, item in enumerate(files, start=1):
        name, raw = item[0], item[1]
        kind = item[2] if len(item) > 2 and item[2] else None      # recognised when uploaded
        if kind is None:
            progress(f"Reading files ({i} of {len(files)})")
            kind = detect(name, _load(raw))
        if kind is None:
            raise ValueError(f"{name}: unrecognised file. Upload the old system's reports as exported (CSV or Excel), "
                             "or the staff template.")
        detected.append((name, kind, raw))
    kinds = [k for _, k, _ in detected]
    dup = {k for k in kinds if kinds.count(k) > 1}
    if dup:
        raise ValueError("Two files of the same kind were chosen: " + ", ".join(LABEL[k] for k in dup) + ". Pick one of each.")
    # the two balance reports are read together
    pend = next(((n, r) for n, k, r in detected if k == "pending"), None)
    owed = next(((n, r) for n, k, r in detected if k == "owed_xlsx"), None)
    detected = [d for d in detected if d[1] not in ("pending", "owed_xlsx")]
    if pend or owed:
        if "services_owed" in kinds:
            raise ValueError("Choose either the Service Value Owed CSV or the Pending Redemption / Service Owed Excel "
                             "reports, not both: they hold the same balances.")
        detected.append((" + ".join(n for n, _ in (pend, owed) if n), "balances",
                         (owed[1] if owed else None, pend[1] if pend else None)))
    jobs = sorted(((ORDER.index(k), n, k, r) for n, k, r in detected), key=lambda j: j[:2])
    reports = []
    try:
        with transaction.atomic():
            for step, (_, name, kind, raw) in enumerate(jobs, start=1):
                progress(f"{'Checking' if dry_run else 'Importing'} {step} of {len(jobs)}: {LABEL[kind]}")
                try:
                    with transaction.atomic():
                        rep = run(kind, raw, by, dry_run=False, filename=name, _audit=not dry_run, preview=dry_run,
                                  _in_batch=True)
                except ValueError as e:
                    raise ValueError(f"{name}: {e}")
                except DatabaseError as e:
                    reason = (str(e).strip().splitlines() or [type(e).__name__])[0][:200]
                    raise ValueError(f"{name} ({LABEL[kind]}): the database refused a value: {reason}. "
                                     "Nothing was saved. Please send this message to Rudra Tech.")
                rep["filename"], rep["label"] = name, LABEL[kind]
                reports.append(rep)
            if dry_run:
                raise Rollback()
    except Rollback:
        for rep in reports:
            rep["dry_run"] = True
            rep["passwords"] = []
    finally:
        _OUTLETS.clear()
        _BEAT[0] = None
    return reports


def run(kind, raw, by, dry_run=True, filename="", _audit=True, preview=False, _in_batch=False):
    """Import one file. Returns a report; with dry_run nothing is kept."""
    if not _in_batch:
        _OUTLETS.clear()
    from sales.legacy_group import IMPORTERS, import_balances
    fn = {"customers": import_customers, "products_owed": import_products_owed, "services": import_services,
          "services_owed": import_services_owed, **IMPORTERS}.get(kind)
    if kind == "balances":
        fn = lambda raw, by, report: import_balances(  # noqa: E731
            _load(raw[0]) if raw[0] is not None else None, _load(raw[1]) if raw[1] is not None else None, by, report)
    else:
        raw = _load(raw)
    if kind == "staff":
        from core.staff_template import import_staff
        fn = import_staff
    if fn is None:
        raise ValueError("Unrecognised file. Upload the Customer Creation report, the Product Owed to Customer "
                         "report, the Service Listing report, the Service Value Owed report (all as CSV), or the staff Excel template.")
    report = _report(kind)
    report["_preview"] = preview or dry_run
    try:
        with transaction.atomic():
            try:
                fn(raw, by, report)
            except Exception:
                if not _in_batch:
                    _OUTLETS.clear()
                raise
            if dry_run:
                raise Rollback()
            if _audit:
                audit.log(f"import.{kind}", actor=by, entity="Import", entity_id=kind,
                          after={"file": filename} | {k: report[k] for k in ("created", "updated", "skipped")}
                          | {"summary": report["summary"]} | report.get("audit", {}))
    except Rollback:
        if not _in_batch:
            _OUTLETS.clear()
    report.pop("_preview", None)
    report.pop("audit", None)
    if dry_run and report.get("passwords"):
        report["passwords"] = []  # rolled back; real passwords are shown after the actual import
    report["dry_run"] = dry_run
    return report


# ---------------------------------------------------------------- customers
def import_customers(raw, by, report):
    from people.models import Client
    head, rows = _rows_after_header(raw, "Date Created")
    ix = {k.strip(): i for i, k in enumerate(head)}

    def col(r, name):
        i = ix.get(name)
        return r[i] if i is not None and i < len(r) else ""

    data = [r for r in rows if r and _blank(r[0]) and r[0].strip() != "Total"]
    # Oldest first: when two clients share a phone, the first one registered keeps the app login.
    data.sort(key=lambda r: (_date(col(r, "Date Created")) or datetime.min.date(), col(r, "Time Created")))
    phones_seen, shared = {}, []
    for n, r in enumerate(data, start=1):
        code, name = _split_customer(col(r, "Customer"))
        mem = _blank(col(r, "Membership #"))[:30]
        client = (Client.objects.select_related("user").filter(membership_no=mem).first() if mem else None) \
            or (Client.objects.select_related("user").filter(code=code).first() if code else None)
        if client:
            code = client.code
        elif not code or Client.objects.filter(code=code).exists():
            code = mem        # newer clients have no short code in their name: the membership number is used
        if not code:
            report["skipped"] += 1
            report["problems"].append(f"Row {n}: no client code or membership number for '{col(r, 'Customer')}'")
            continue
        outlet = _outlet(col(r, "Outlet"), report)
        phone = _phone(col(r, "Contact #1"))
        login_phone = phone
        if phone:
            other = User.objects.filter(phone=phone).exclude(pk=client.user_id if client else None).first()
            if other or phone in phones_seen:
                owner = phones_seen.get(phone) or (other.client.code if hasattr(other, "client") else other.name)
                shared.append(f"{code} shares {phone} with {owner}")
                login_phone = ""
            else:
                phones_seen[phone] = code
        if not login_phone:
            login_phone = f"~{code}"  # not a real number: this client can't sign in to the app yet
        created_at = None
        d = _date(col(r, "Date Created"))
        if d:
            try:
                t = datetime.strptime(_blank(col(r, "Time Created")), "%I:%M %p").time()
            except ValueError:
                t = datetime.min.time()
            created_at = timezone.make_aware(datetime.combine(d, t))
        fields = dict(
            membership_no=_blank(col(r, "Membership #"))[:30], salutation=_blank(col(r, "Salutation"))[:10],
            date_of_birth=_date(col(r, "Date of Birth")), nationality=_blank(col(r, "Nationality"))[:4],
            source=_blank(col(r, "Source")).title()[:30], first_visit=_date(col(r, "First Visit")),
            contact_phone=phone if login_phone != phone else "", home_outlet=outlet,
            legacy_consultant=_blank(col(r, "Consultant"))[:80], legacy_created_at=created_at,
            legacy_total_sales=_money(col(r, "Total Sales")), legacy_total_paid=_money(col(r, "Total Payment")),
            outstanding=_money(col(r, "Owing")),
        )
        notes = [x for x in (_blank(col(r, "Customer Notes")),
                             ("Drug allergies: " + _blank(col(r, "Drug Allergies"))) if _blank(col(r, "Drug Allergies")) else "",
                             ("Medical condition: " + _blank(col(r, "Current Illness / Medical Condition")))
                             if _blank(col(r, "Current Illness / Medical Condition")) else "") if x]
        email = _blank(col(r, "Email")).lower()
        if client:
            u = client.user
            u.name, u.email = name, email or u.email
            if u.phone.startswith("~") and login_phone and not login_phone.startswith("~"):
                u.phone = login_phone
            u.save()
            for k, v in fields.items():
                setattr(client, k, v)
            if notes and not client.skin_notes:
                client.skin_notes = "\n".join(notes)
            client.save()
            report["updated"] += 1
        else:
            u = User.objects.create_user(login_phone, name=name, role=Role.CLIENT, email=email)
            Client.objects.create(user=u, code=code, skin_notes="\n".join(notes), **fields)
            report["created"] += 1
    total_owing = sum((_money(col(r, "Owing")) for r in data), Decimal("0"))
    report["summary"] = {"clients_in_file": len(data), "clients_owing_money": sum(1 for r in data if _money(col(r, "Owing")) > 0),
                         "total_owing": str(total_owing), "shared_phone_numbers": len(shared),
                         "total_sales": str(sum((_money(col(r, "Total Sales")) for r in data), Decimal("0"))),
                         "total_paid": str(sum((_money(col(r, "Total Payment")) for r in data), Decimal("0")))}
    if shared:
        report["notes"].append(f"{len(shared)} clients share a phone number with another client. The first one "
                               "registered keeps the app login; the others are saved with their number on their "
                               "profile but can't sign in to the app until they have their own number: "
                               + "; ".join(shared))


# ---------------------------------------------------------------- products owed
def import_products_owed(raw, by, report):
    from catalog.models import Product
    from sales.models import ProductOwed
    from sales.legacy_group import require_full
    require_full(raw, "Product Owed to Customer")
    head, rows = _rows_after_header(raw, "Trans #")
    if ProductOwed.objects.filter(source="migration", collected__gt=0).exists():
        raise ValueError("Some migrated items have already been collected in the new system, so this report "
                         "can't be imported again over them. Contact Rudra Tech.")
    ProductOwed.objects.filter(source="migration").delete()   # re-import replaces the previous migration

    client, lines, grand = None, [], None
    for r in rows:
        if not r or not _blank(r[0]):
            continue
        first = r[0].strip()
        if first == "Grand Total":
            grand = r
            continue
        if first == "Total":
            continue
        if _is_client_header(r):
            client = _client_from_header(first, report)
            continue
        if client is None:
            report["skipped"] += 1
            report["problems"].append(f"Item {first} has no client above it")
            continue
        lines.append((client, r))

    singles, per_unit, names = defaultdict(list), defaultdict(list), {}
    for _, r in sorted(lines, key=lambda x: (_date(x[1][1]) or datetime.min.date(), x[1][2])):
        m = PRODUCT_RE.match(_blank(r[4]))
        sku, pname = (m.group(1).strip(), m.group(2).strip()) if m else (_blank(r[4])[:30], _blank(r[4]))
        names[sku] = pname          # oldest -> newest, so the name used on the latest sale wins
        q = int(_money(r[5]))
        if q > 0:
            unit = (_money(r[6]) / q).quantize(Decimal("0.01"))
            (singles if q == 1 else per_unit)[sku].append(unit)
    new_products = []
    for sku, pname in names.items():
        units = singles.get(sku) or per_unit.get(sku) or [Decimal("0")]   # single-item sales show the real price
        common = Counter(units).most_common(1)[0][0]
        p, made = Product.objects.get_or_create(sku=sku[:30], defaults=dict(
            name=pname[:120], normal_price=common, min_price=min(common, min(units)), max_price=max(units),
            sold_in_eshop=False))
        if not made and p.name != pname[:120] and p.normal_price == 0:
            p.name = pname[:120]
            p.save(update_fields=["name"])
        if made:
            new_products.append(f"{sku} {p.name} (RM {common})")

    owed_value = owed_qty = owing = Decimal("0")
    for client, r in lines:
        m = PRODUCT_RE.match(_blank(r[4]))
        sku = (m.group(1).strip() if m else _blank(r[4])[:30])[:30]
        product = Product.objects.get(sku=sku)
        outlet = _outlet(r[3], report)
        product.outlets.add(outlet)
        if client.home_outlet_id is None:
            client.home_outlet = outlet
            client.save(update_fields=["home_outlet"])
        d = _date(r[1])
        try:
            t = datetime.strptime(_blank(r[2]), "%H:%M:%S").time()
        except ValueError:
            t = datetime.min.time()
        qty = int(_money(r[5]))
        ProductOwed.objects.create(
            client=client, product=product, outlet=outlet, quantity=qty, value=_money(r[6]),
            client_owing=_money(r[7]), reference=_blank(r[0])[:40],
            sold_at=timezone.make_aware(datetime.combine(d, t)) if d else None,
            status=ProductOwed.Status.ACTIVE if (_blank(r[9]) or "Active").lower() == "active" else ProductOwed.Status.CANCELLED,
            source="migration")
        report["created"] += 1
        owed_qty += qty
        owed_value += _money(r[6])
        owing += _money(r[7])
    report["summary"] = {"items": len(lines), "clients": len({c.pk for c, _ in lines}), "quantity": str(owed_qty),
                         "value": str(owed_value), "client_owing": str(owing)}
    if grand:
        expected = {"quantity": _money(grand[5]), "value": _money(grand[6]), "client_owing": _money(grand[7])}
        ok = expected == {"quantity": owed_qty, "value": owed_value, "client_owing": owing}
        report["summary"]["matches_report_grand_total"] = ok
        if not ok:
            report["problems"].append(f"Totals differ from the report's Grand Total {expected}")
    if new_products:
        report["notes"].append(f"{len(new_products)} products were added to the catalogue with the most common "
                               "price from these sales as their normal and minimum price. Please check their "
                               "prices in Services & Pricing: " + "; ".join(new_products))


# ---------------------------------------------------------------- services (treatment menu)
DURATION_RE = re.compile(r"(\d+)\s*Hour.*?(\d+)\s*Minute", re.I)
MYR_RE = re.compile(r"STANDARD \(Female MYR ([\d.]+)\)")
PCT_RE = re.compile(r"STANDARD \(Female ([\d.]+)%\)")
NOT_BOOKABLE = {"VOUCHER", "OFFICE", "PROMO", "TOP UP", "AC TOP UP"}


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], start=1)}


def _price_range(v):
    v = _blank(v).replace(",", "")
    if not v:
        return Decimal("0"), Decimal("0")
    m = re.match(r"^([A-Za-z]{3})-(\d+)$", v)       # Excel turned '8 - 99' into the date 'Aug-99'
    if m and m.group(1).lower() in MONTHS:
        v = f"{MONTHS[m.group(1).lower()]} - {m.group(2)}"
    parts = [p.strip() for p in v.split(" - ")]
    try:
        lo, hi = Decimal(parts[0]), Decimal(parts[-1])
    except InvalidOperation:
        raise ValueError(f"price '{v}' isn't a number")
    return min(lo, hi), max(lo, hi)


def import_services(raw, by, report):
    """Service Listing by Outlet -> Services (upsert by SKU), categories, duration, price range,
    fixed-RM incentive as service points. FOC copies come in switched off."""
    from catalog.models import Category, Service
    head, rows = _rows_after_header(raw, "Service")
    ix = {k.strip(): i for i, k in enumerate(head)}

    def col(r, name):
        i = ix.get(name)
        return r[i] if i is not None and i < len(r) else ""

    outlet, seen, pct, dupes, foc, trials, outlets_used = None, {}, [], [], 0, 0, set()
    for n, r in enumerate(rows, start=1):
        if not r or not any(x.strip() for x in r):
            continue
        name = " ".join(r[0].split())
        if not _blank(col(r, "SKU")):
            if OUTLET_RE.match(name):
                outlet = _outlet(name, report)
                outlets_used.add(outlet.code)
            continue
        try:
            sku = col(r, "SKU").strip().upper()
            name = re.sub(r"(?<=[A-Z])0\.00$", "", name)  # stray '0.00' glued to a name in the old system
            typ = _blank(col(r, "Type")).upper()
            cat_name = _blank(col(r, "Category")).upper() or "OTHER"
            is_foc = typ in ("FOC", "-", "") or sku.endswith("-F")
            is_trial = typ == "TRIAL" or cat_name == "TRIAL" or sku.endswith("-T")
            # the old system reuses some SKUs for different services; keep both, the later one gets a suffix
            key, k = sku, 1
            while key in seen and seen[key] != name.lower():
                k += 1
                key = f"{sku}-{k}"[:30]
            if key in seen:
                dupes.append(f"{sku} {name}")
                report["skipped"] += 1
                continue
            seen[key] = name.lower()
            if key != sku:
                report["notes"].append(f"SKU {sku} is used for more than one service in the old system; "
                                       f"'{name}' was saved as {key}.")
            lo, hi = _price_range(col(r, "Cash Price"))
            m = DURATION_RE.search(col(r, "Duration"))
            minutes = max(5, int(m.group(1)) * 60 + int(m.group(2))) if m else 60
            inc = col(r, "Incentive Payout")
            fixed = MYR_RE.search(inc)
            p = PCT_RE.search(inc)
            label = name + (" (FOC)" if is_foc and "FOC" not in name.upper() else "")
            cat = Category.objects.get_or_create(name=cat_name[:80])[0]
            defaults = dict(name=label[:120], category=cat, normal_price=lo, min_price=lo, max_price=hi,
                            duration_min=minutes, service_points=Decimal(fixed.group(1)) if fixed else Decimal("0"),
                            one_per_client=is_trial and not is_foc,
                            bookable_in_app=not is_foc and cat_name not in NOT_BOOKABLE)
            # on/off is only set the first time, so re-importing never undoes a switch HQ flipped
            svc, created = Service.objects.update_or_create(
                sku=key, defaults=defaults, create_defaults=defaults | {"is_active": not is_foc})
            if outlet:
                svc.outlets.add(outlet)
            report["created" if created else "updated"] += 1
            foc += is_foc
            trials += is_trial and not is_foc
            if p and Decimal(p.group(1)) > 0 and not is_foc:
                pct.append((key, name, p.group(1)))
        except ValueError as e:
            report["skipped"] += 1
            report["problems"].append(f"Row {n} ({name}): {e}")
    if foc:
        report["notes"].append(f"{foc} free-of-charge (FOC) copies were imported switched off, so nothing can be rung up "
                               "for free by accident. Switch one on in Services & Pricing when you need it.")
    if dupes:
        report["notes"].append(f"{len(dupes)} rows were exact repeats and skipped: " + "; ".join(dupes))
    if pct:
        report["notes"].append(f"{len(pct)} services pay the beautician a percentage in the old system (e.g. "
                               f"{pct[0][1]} {pct[0][2]}%). Percentages weren't applied: set them in Commission Rules "
                               "once you've confirmed how they should work. Fixed RM incentives were saved as service points.")
    report["summary"] = {"services": report["created"] + report["updated"], "free_of_charge_copies": foc,
                         "trials": trials, "percent_incentives_to_review": len(pct),
                         "outlets": ", ".join(sorted(outlets_used)) or "none"}


# ---------------------------------------------------------------- treatment sessions owed (package balances)
def import_services_owed(raw, by, report):
    """Service Value Owed to Customer -> PackageBalance per sale line (source=migration).
    Re-importing replaces earlier migrated balances, unless sessions have already been used from them."""
    from catalog.models import Category, Service
    from people.models import PackageBalance, SessionLedger
    from sales.legacy_group import require_full
    require_full(raw, "Service Value Owed")
    head, rows = _rows_after_header(raw, "Trans #")
    ix = {k.strip(): i for i, k in enumerate(head)}

    def col(r, name):
        i = ix.get(name)
        return r[i] if i is not None and i < len(r) else ""

    from bookings.models import AppointmentItem
    used = SessionLedger.objects.filter(balance__source="migration").exclude(kind__in=["PURCHASE", "ADJUST"]).exists() \
        or AppointmentItem.objects.filter(package_balance__source="migration").exists()
    if used:
        raise ValueError("Sessions from the migrated packages have already been booked or used in the new system, so this "
                         "report can't be imported again over them. Contact Rudra Tech.")
    PackageBalance.objects.filter(source="migration").delete()

    client, grand, qty_sum, val_sum, owing_sum = None, None, 0, Decimal("0"), Decimal("0")
    clients, locked, new_services, cancelled = set(), [], [], 0
    for n, r in enumerate(rows, start=1):
        if not r or not _blank(r[0]):
            continue
        first = r[0].strip()
        if first == "Grand Total":
            grand = r
            continue
        if first == "Total":
            continue
        if _is_client_header(r):
            client = _client_from_header(first, report)
            continue
        if client is None:
            report["skipped"] += 1
            report["problems"].append(f"Row {n} ({first}) has no client above it")
            continue
        m = PRODUCT_RE.match(_blank(col(r, "Service")))
        sku, sname = (m.group(1).strip().upper(), m.group(2).strip()) if m else ("", _blank(col(r, "Service")))
        qty = int(_money(col(r, "Owed Services Qty")))
        value, owing = _money(col(r, "Owing Value")), _money(col(r, "Customer Owing"))
        qty_sum += qty
        val_sum += value
        owing_sum += owing
        if (_blank(col(r, "Status")) or "Active").lower() != "active":
            cancelled += 1
            continue
        svc = Service.objects.filter(sku=sku).first() if sku else None
        if svc is None:
            unit = (value / qty).quantize(Decimal("0.01")) if qty else Decimal("0")
            svc = Service.objects.create(sku=(sku or f"MIG-{n}")[:30], name=sname[:120], normal_price=unit,
                                         min_price=unit, max_price=unit,
                                         category=Category.objects.get_or_create(name="OTHER")[0])
            new_services.append(f"{svc.sku} {svc.name}")
        outlet = _outlet(col(r, "Outlet"), report)
        svc.outlets.add(outlet)      # clients must be able to redeem where they bought
        if client.home_outlet_id is None:
            client.home_outlet = outlet
            client.save(update_fields=["home_outlet"])
        bal = PackageBalance.objects.create(
            client=client, service=svc, sessions_total=qty, sessions_left=qty, source="migration",
            value=value, client_owing=owing, reference=_blank(col(r, "Trans #"))[:40],
            note=_blank(col(r, "Promo"))[:120], sold_at=_when(col(r, "SO Date"), col(r, "SO Time")))
        if qty:
            SessionLedger.objects.create(balance=bal, delta=qty, kind=SessionLedger.Kind.PURCHASE, by=by)
        else:
            locked.append(f"{client.code} {sname} (owes RM {owing})")
        clients.add(client.pk)
        report["created"] += 1
    report["summary"] = {"packages": report["created"], "clients": len(clients), "sessions": qty_sum,
                         "value": str(val_sum), "client_owing": str(owing_sum)}
    if grand:
        exp = (int(_money(grand[6])), _money(grand[7]), _money(grand[8]))
        report["summary"]["matches_report_grand_total"] = exp == (qty_sum, val_sum, owing_sum)
    if locked:
        report["notes"].append(f"{len(locked)} packages have 0 sessions available because the client hasn't paid "
                               "enough yet. They're kept so you can see them; add sessions once she pays: "
                               + "; ".join(locked))
    if new_services:
        report["notes"].append("These treatments weren't in the service menu and were added: " + "; ".join(new_services))
    if cancelled:
        report["notes"].append(f"{cancelled} lines weren't Active and were skipped.")
