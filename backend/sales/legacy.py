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

from django.db import transaction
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
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
    return raw


def detect(filename, raw):
    if filename.lower().endswith((".xlsx", ".xlsm")):
        return "staff"
    first = _text(raw).lstrip("\ufeff").splitlines()[0].strip().strip('"').lower() if raw else ""
    if first.startswith("customer creation"):
        return "customers"
    if first.startswith("product owed"):
        return "products_owed"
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
    parts = _blank(s).split()
    for i, t in enumerate(parts):
        if CODE_RE.match(t):
            name = " ".join(parts[:i] + parts[i + 1:])
            return t, name.title()
    return "", " ".join(parts).title()


def _outlet(label, report):
    """'(BK) SEDUISANT SKIN & BODYLINE SDN BHD' -> Outlet BK (created once if missing)."""
    m = OUTLET_RE.match(_blank(label))
    code = (m.group(1) if m else (_blank(label)[:6] or "HQ")).upper()[:10]
    o = Outlet.objects.filter(code=code).first()
    if o is None:
        o = Outlet.objects.create(code=code, name=f"Séduisant {code}", address=(m.group(2).title() if m else ""),
                                  visible_in_app=False)
        report["notes"].append(f"Created outlet {code} (\"{o.name}\"). Add its address, hours and GPS in Outlets, "
                               "then switch on 'Shown in the client app'.")
    return o


def _rows_after_header(text, first_col):
    rows = list(csv.reader(io.StringIO(_text(text))))
    for i, r in enumerate(rows):
        if r and r[0].strip().lstrip("\ufeff") == first_col:
            return r, rows[i + 1:]
    raise ValueError(f"Couldn't find the '{first_col}' header row. Export the report again as CSV.")


def _report(kind):
    return {"kind": kind, "created": 0, "updated": 0, "skipped": 0, "problems": [], "notes": [], "summary": {}}


def run(kind, raw, by, dry_run=True, filename=""):
    """Import one file. Returns a report; with dry_run nothing is kept."""
    fn = {"customers": import_customers, "products_owed": import_products_owed}.get(kind)
    if kind == "staff":
        from core.staff_template import import_staff
        fn = import_staff
    if fn is None:
        raise ValueError("Unrecognised file. Upload the Customer Creation report, the Product Owed to Customer "
                         "report (both as CSV), or the staff Excel template.")
    report = _report(kind)
    try:
        with transaction.atomic():
            fn(raw, by, report)
            if dry_run:
                raise Rollback()
            audit.log(f"import.{kind}", actor=by, entity="Import", entity_id=filename[:60],
                      after={k: report[k] for k in ("created", "updated", "skipped")} | {"summary": report["summary"]})
    except Rollback:
        pass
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
        if not code:
            report["skipped"] += 1
            report["problems"].append(f"Row {n}: no client code in '{col(r, 'Customer')}'")
            continue
        outlet = _outlet(col(r, "Outlet"), report)
        phone = _phone(col(r, "Contact #1"))
        client = Client.objects.select_related("user").filter(code=code).first()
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
    from people.models import Client
    from sales.models import ProductOwed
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
        if "· Contact #1:" in first or (len(r) > 1 and not any(_blank(x) for x in r[1:]) and not first.startswith("SO/")):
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
