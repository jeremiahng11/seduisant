"""Import the client's onboarding spreadsheets (CSV, see onboarding/templates).

    python manage.py import_data onboarding/data --dry-run   # validate only, nothing saved
    python manage.py import_data onboarding/data             # import (safe to re-run: rows are upserted)

Files are optional and processed in numeric order; each is matched by prefix (01_…, 02_…).
03_staff_hr_private.csv holds salaries: keep it out of git and delete it after import.
"""
import csv
from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import Category, Package, Product, PromoCampaign, PromoItem, Service, Stock
from compensation.models import CommissionRule, MonthlyTarget, SalaryProfile
from core.models import OperatingHours, Outlet, Role, User
from people.models import Client, CommissionGroup, PackageBalance, StaffProfile
from workforce.models import ExtraHoursPermission, LeaveEntitlement, LeaveType

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class RowError(Exception):
    pass


def yes(v):
    return str(v or "").strip().lower() in ("yes", "y", "true", "1")


def dec(v, field, required=True):
    v = (v or "").strip().replace(",", "")
    if not v:
        if required:
            raise RowError(f"{field} is required")
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        raise RowError(f"{field}: '{v}' is not a number")


def day(v, field, required=False):
    v = (v or "").strip()
    if not v:
        if required:
            raise RowError(f"{field} is required")
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise RowError(f"{field}: '{v}' must be YYYY-MM-DD")


def phone(v):
    p = "".join(ch for ch in (v or "") if ch.isdigit() or ch == "+")
    if p.startswith("0"):
        p = "+6" + p                      # Malaysian local format 012… → +6012…
    if not p.startswith("+") or len(p) < 10:
        raise RowError(f"phone '{v}' must be like +60123456789")
    return p


class Command(BaseCommand):
    help = "Import onboarding CSV files (outlets, staff, catalog, commission, clients, packages, promos)."

    def add_arguments(self, parser):
        parser.add_argument("folder")
        parser.add_argument("--dry-run", action="store_true", help="Validate everything, then roll back")

    def handle(self, folder, dry_run=False, **_):
        root = Path(folder)
        if not root.is_dir():
            raise CommandError(f"{root} is not a folder")
        self.errors, self.counts = [], {}
        steps = [
            ("01_", self.outlets), ("02_", self.staff), ("03_", self.staff_hr), ("04_", self.services),
            ("05_", self.packages), ("06_", self.products), ("07_", self.rules), ("08_", self.clients),
            ("09_", self.client_packages), ("10_", self.promos),
        ]
        with transaction.atomic():
            for prefix, fn in steps:
                files = sorted(root.glob(f"{prefix}*.csv"))
                for f in files:
                    with f.open(newline="", encoding="utf-8-sig") as fh:
                        for n, row in enumerate(csv.DictReader(fh), start=2):
                            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
                            if not any(row.values()):
                                continue
                            try:
                                with transaction.atomic():
                                    fn(row)
                                self.counts[f.name] = self.counts.get(f.name, 0) + 1
                            except (RowError, Exception) as e:  # noqa: BLE001 — report every bad row
                                self.errors.append(f"{f.name} line {n}: {e}")
            for name, c in self.counts.items():
                self.stdout.write(f"  {name}: {c} rows ok")
            if self.errors:
                self.stdout.write(self.style.ERROR(f"{len(self.errors)} problem(s):"))
                for e in self.errors:
                    self.stdout.write("  - " + e)
            if dry_run or self.errors:
                transaction.set_rollback(True)
                self.stdout.write(self.style.WARNING("Nothing saved (dry run or errors). Fix and re-run."))
            else:
                self.stdout.write(self.style.SUCCESS("Import complete."))

    # ── lookups ──────────────────────────────────────────────────────────────
    def outlet(self, code):
        try:
            return Outlet.objects.get(code=code)
        except Outlet.DoesNotExist:
            raise RowError(f"unknown outlet code '{code}'")

    def outlets_for(self, codes):
        codes = (codes or "ALL").upper()
        if codes == "ALL":
            return list(Outlet.objects.filter(is_active=True))
        return [self.outlet(c.strip()) for c in codes.split(";") if c.strip()]

    def staff_by_code(self, code):
        try:
            return StaffProfile.objects.select_related("user").get(user__staff_code=code)
        except StaffProfile.DoesNotExist:
            raise RowError(f"unknown staff code '{code}'")

    def item(self, sku):
        for model in (Service, Package, Product):
            obj = model.objects.filter(sku=sku).first()
            if obj:
                return obj
        raise RowError(f"unknown SKU '{sku}'")

    def priced(self, row):
        lo, mid, hi = dec(row["min_price"], "min_price"), dec(row["normal_price"], "normal_price"), dec(row["max_price"], "max_price")
        if not (lo <= mid <= hi):
            raise RowError(f"prices must satisfy min ≤ normal ≤ max (got {lo} / {mid} / {hi})")
        return {"name": row["name"], "min_price": lo, "normal_price": mid, "max_price": hi, "is_active": True}

    # ── importers ────────────────────────────────────────────────────────────
    def outlets(self, r):
        o, _ = Outlet.objects.update_or_create(code=r["code"].upper(), defaults={
            "name": r["name"], "address": r["address"], "phone": r.get("phone", ""),
            "latitude": dec(r.get("latitude"), "latitude", False), "longitude": dec(r.get("longitude"), "longitude", False),
            "geofence_m": int(r.get("geofence_m") or 60),
            "network_ips": [ip.strip() for ip in r.get("wifi_public_ips", "").split(";") if ip.strip()],
        })
        for i, d in enumerate(DAYS):
            v = r.get(d, "").lower()
            if not v:
                continue
            if v == "closed":
                OperatingHours.objects.update_or_create(outlet=o, weekday=i, defaults={"is_open": False})
                continue
            try:
                a, b = (time.fromisoformat(x.strip()) for x in v.split("-"))
            except ValueError:
                raise RowError(f"{d}: '{v}' must be like 10:00-21:00 or closed")
            OperatingHours.objects.update_or_create(outlet=o, weekday=i, defaults={"is_open": True, "opens": a, "closes": b})

    def staff(self, r):
        role = r["role"].upper()
        if role not in Role.values or role == Role.CLIENT:
            raise RowError(f"role '{r['role']}' must be one of {', '.join(v for v in Role.values if v != 'CLIENT')}")
        if role == Role.OWNER:
            raise RowError("Owner accounts are created by Rudra Tech directly, not by import")
        outlet = self.outlet(r["outlet_code"]) if r.get("outlet_code") else None
        if role in (Role.OUTLET_MANAGER, Role.FRONT_DESK, Role.STAFF) and not outlet:
            raise RowError("outlet_code is required for outlet staff")
        u = User.objects.filter(staff_code=r["staff_code"]).first()
        fields = {"name": r["name"], "phone": phone(r["phone"]), "email": r.get("email", ""), "role": role, "outlet": outlet}
        if u:
            for k, v in fields.items():
                setattr(u, k, v)
            u.save()
        else:
            u = User.objects.create_user(fields.pop("phone"), None, staff_code=r["staff_code"], **fields)
        grp = CommissionGroup.objects.get_or_create(name=r["commission_group"])[0] if r.get("commission_group") else None
        sp, _ = StaffProfile.objects.update_or_create(user=u, defaults={
            "position": r.get("position", ""), "is_beautician": yes(r.get("is_beautician")), "commission_group": grp,
            "is_team_leader": yes(r.get("is_team_leader")),
            "tl_override_enabled": bool(dec(r.get("tl_override_rate"), "tl_override_rate", False)),
            "tl_override_rate": dec(r.get("tl_override_rate"), "tl_override_rate", False) or Decimal("0"),
            "joined": day(r.get("joined"), "joined"),
        })
        if r.get("team_leader_code"):
            sp.team_leader = self.staff_by_code(r["team_leader_code"])
            sp.save(update_fields=["team_leader"])
        ExtraHoursPermission.objects.get_or_create(staff=sp)
        self._qualified = getattr(self, "_qualified", [])
        self._qualified.append((sp, r.get("qualified_skus", "")))

    def staff_hr(self, r):
        sp = self.staff_by_code(r["staff_code"])
        if r.get("basic_salary"):
            SalaryProfile.objects.update_or_create(staff=sp, defaults={
                "basic_salary": dec(r["basic_salary"], "basic_salary"),
                "fixed_allowance": dec(r.get("fixed_allowance"), "fixed_allowance", False) or Decimal("0"),
                "effective_from": day(r.get("effective_from"), "effective_from", True),
                "epf_no": r.get("epf_no", ""), "socso_no": r.get("socso_no", ""), "tax_no": r.get("tax_no", ""),
                "bank_name": r.get("bank_name", ""), "bank_account_last4": r.get("bank_account_last4", "")[-4:],
            })
        mode = (r.get("extra_hours_mode") or "TIME_OFF_ONLY").upper()
        if mode not in ExtraHoursPermission.Mode.values:
            raise RowError("extra_hours_mode must be TIME_OFF_ONLY or TIME_OFF_OR_PAY")
        rate = dec(r.get("extra_hours_rate"), "extra_hours_rate", mode == "TIME_OFF_OR_PAY")
        ExtraHoursPermission.objects.update_or_create(staff=sp, defaults={"mode": mode, "hourly_rate": rate})
        year = date.today().year
        for lt in LeaveType.objects.all():
            if r.get(lt.code):
                LeaveEntitlement.objects.update_or_create(staff=sp, leave_type=lt, year=year,
                                                          defaults={"days": dec(r[lt.code], lt.code)})
        if r.get("monthly_target"):
            amt = dec(r["monthly_target"], "monthly_target")
            today = date.today()
            for m in range(today.month, 13):
                MonthlyTarget.objects.update_or_create(staff=sp, year=today.year, month=m, defaults={"amount": amt})

    def services(self, r):
        cat = Category.objects.get_or_create(name=r["category"] or "General")[0]
        s, _ = Service.objects.update_or_create(sku=r["sku"], defaults={
            **self.priced(r), "category": cat,
            "duration_min": int(r.get("duration_min") or 60), "buffer_min": int(r.get("buffer_min") or 10),
            "service_points": dec(r.get("service_points"), "service_points", False) or Decimal("0"),
            "bookable_in_app": yes(r.get("bookable_in_app", "yes")), "one_per_client": yes(r.get("one_per_client")),
            "consent_required": yes(r.get("consent_required")), "description": r.get("description", ""),
        })
        s.outlets.set(self.outlets_for(r.get("outlet_codes")))
        for sp, skus in getattr(self, "_qualified", []):
            if r["sku"] in [x.strip() for x in skus.split(";")]:
                sp.qualified_services.add(s)

    def packages(self, r):
        try:
            svc = Service.objects.get(sku=r["service_sku"])
        except Service.DoesNotExist:
            raise RowError(f"unknown service_sku '{r['service_sku']}'")
        p, _ = Package.objects.update_or_create(sku=r["sku"], defaults={
            **self.priced(r), "service": svc, "sessions": int(r["sessions"]),
            "validity_days": int(r["validity_days"]) if r.get("validity_days") else None,
        })
        p.outlets.set(self.outlets_for(r.get("outlet_codes")))

    def products(self, r):
        p, _ = Product.objects.update_or_create(sku=r["sku"], defaults={
            **self.priced(r), "brand": r.get("brand", ""), "barcode": r.get("barcode", ""),
            "sold_in_eshop": yes(r.get("sold_in_eshop", "yes")), "is_backbar": yes(r.get("is_backbar")),
        })
        p.outlets.set(self.outlets_for(r.get("outlet_codes")))
        for key, v in r.items():
            if key.startswith("opening_stock_") and v:
                Stock.objects.update_or_create(product=p, outlet=self.outlet(key.removeprefix("opening_stock_")),
                                               defaults={"quantity": int(v)})

    def rules(self, r):
        scope, itype = r["scope"].upper(), (r.get("item_type") or "ANY").upper()
        if scope not in CommissionRule.Scope.values or itype not in CommissionRule.ItemType.values:
            raise RowError("scope must be STANDARD/GROUP/INDIVIDUAL; item_type ANY/SERVICE/PACKAGE/PRODUCT")
        kw = {"scope": scope, "item_type": itype, "group": None, "staff": None,
              "service": None, "package": None, "product": None,
              "valid_from": day(r.get("valid_from"), "valid_from")}
        if scope == "GROUP":
            kw["group"] = CommissionGroup.objects.get_or_create(name=r["group_or_staff"])[0]
        elif scope == "INDIVIDUAL":
            kw["staff"] = self.staff_by_code(r["group_or_staff"])
        if r.get("item_sku"):
            obj = self.item(r["item_sku"])
            kw[type(obj).__name__.lower()] = obj
        CommissionRule.objects.update_or_create(**kw, defaults={
            "rate_percent": dec(r["rate_percent"], "rate_percent"), "valid_to": day(r.get("valid_to"), "valid_to")})

    def clients(self, r):
        p = phone(r["phone"])
        u, _ = User.objects.get_or_create(phone=p, defaults={"name": r["name"], "role": Role.CLIENT, "email": r.get("email", "")})
        if u.role != Role.CLIENT:
            raise RowError(f"{p} already belongs to a staff account")
        u.name = r["name"]
        u.save(update_fields=["name"])
        Client.objects.update_or_create(user=u, defaults={
            "code": r["client_code"], "tier": r.get("tier") or "Member",
            "home_outlet": self.outlet(r["home_outlet_code"]) if r.get("home_outlet_code") else None,
            "consultant": self.staff_by_code(r["consultant_staff_code"]) if r.get("consultant_staff_code") else None,
            "wallet_balance": dec(r.get("wallet_balance"), "wallet_balance", False) or Decimal("0"),
            "points": int(r.get("points") or 0), "marketing_consent": yes(r.get("marketing_consent")),
            "skin_notes": r.get("skin_notes", ""),
        })

    def client_packages(self, r):
        try:
            c = Client.objects.get(code=r["client_code"])
            svc = Service.objects.get(sku=r["service_sku"])
        except (Client.DoesNotExist, Service.DoesNotExist):
            raise RowError("unknown client_code or service_sku")
        pkg = Package.objects.filter(sku=r["package_sku"]).first() if r.get("package_sku") else None
        total, left = int(r["sessions_total"]), int(r["sessions_left"])
        if not 0 <= left <= total:
            raise RowError("sessions_left must be between 0 and sessions_total")
        PackageBalance.objects.update_or_create(client=c, service=svc, package=pkg, source="migration", defaults={
            "sessions_total": total, "sessions_left": left, "expires": day(r.get("expires"), "expires")})

    def promos(self, r):
        camp, _ = PromoCampaign.objects.get_or_create(name=r["campaign"], defaults={
            "starts": day(r["starts"], "starts", True), "ends": day(r["ends"], "ends", True)})
        if r.get("outlet_codes", "ALL").upper() != "ALL":
            camp.outlets.set(self.outlets_for(r["outlet_codes"]))
        obj = self.item(r["item_sku"])
        PromoItem.objects.update_or_create(campaign=camp, **{type(obj).__name__.lower(): obj},
                                           defaults={"promo_price": dec(r["promo_price"], "promo_price")})
        # Campaigns arrive UNAUTHORISED: HQ must press "Authorise" before the promo price can be charged.
