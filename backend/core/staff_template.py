"""Staff Excel template: build it (with dropdowns and an example row) and import it back.

Yellow cells are for HQ to fill. One row per staff member. Salary columns are imported only when
the Owner uploads the file (salaries are Owner-only); otherwise they are ignored and reported.
"""
import io
import secrets
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from core.models import Outlet, Role, User

ROLE_LABELS = {
    "HQ Admin": Role.HQ_ADMIN, "HR Admin": Role.HR_ADMIN, "Outlet Manager": Role.OUTLET_MANAGER,
    "Front Desk": Role.FRONT_DESK, "Beautician / Staff": Role.STAFF, "Accounts": Role.ACCOUNTS,
}
PAY_OPTIONS = {"Time-off only": "TIME_OFF_ONLY", "Time-off or payment": "TIME_OFF_OR_PAY"}
# (header, width, required, help)
COLUMNS = [
    ("Staff code", 12, True, "Your own short code, e.g. BK-01. Must be unique."),
    ("Full name", 24, True, "As it should appear in the system."),
    ("Mobile number", 16, True, "Used to sign in, e.g. 012-345 6789."),
    ("Email", 24, False, ""),
    ("Role", 18, True, "Choose from the list."),
    ("Outlet code", 11, True, "Home outlet, e.g. BK. Leave empty only for HQ Admin, HR Admin and Accounts."),
    ("Position", 18, False, "Job title, e.g. Senior Beautician."),
    ("Does treatments?", 13, True, "Yes for beauticians, and for managers who also do treatments."),
    ("Name in old system", 20, False, "Exactly as in the old system's Consultant column, so clients are linked to her."),
    ("Commission group", 18, False, "e.g. Senior Beauticians. Leave empty for the standard rate."),
    ("Team leader (staff code)", 14, False, "Staff code of her team leader, if any."),
    ("Is team leader?", 12, False, ""),
    ("Team-leader override %", 13, False, "e.g. 2 for 2% of the team's sales."),
    ("Date joined", 13, False, "Day/month/year."),
    ("Basic salary (RM)", 13, False, "Owner only. Ignored if HQ uploads the file."),
    ("Fixed allowance (RM)", 13, False, "Owner only."),
    ("Annual leave days", 11, False, "Days per year. Empty = default (14)."),
    ("Medical leave days", 11, False, "Empty = default (14)."),
    ("Hospitalisation days", 12, False, "Empty = default (60)."),
    ("Emergency leave days", 11, False, "Empty = default (3)."),
    ("Extra hours: pay option", 18, False, "Time-off only (default) or Time-off or payment. HR-only setting."),
    ("Extra-hours rate (RM/hour)", 13, False, "Only if paid."),
    ("Monthly sales target (RM)", 14, False, "Used for the 50% rule when the target is missed."),
]
HEADERS = [c[0] for c in COLUMNS]
INK, BRONZE, BLUSH, FILL_ME, GREY = "2B3238", "8D571F", "F6EDE8", "FFF7CC", "EEEEEE"


def build(old_names=()):
    wb = Workbook()
    ws = wb.active
    ws.title = "Staff"
    font, bold = Font(name="Arial", size=10), Font(name="Arial", size=10, bold=True, color="FFFFFF")
    thin = Side(style="thin", color="D9D4CF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, (h, w, req, tip) in enumerate(COLUMNS, start=1):
        c = ws.cell(row=1, column=i, value=h + (" *" if req else ""))
        c.font, c.fill, c.border = bold, PatternFill("solid", fgColor=INK if req else BRONZE), border
        c.alignment = Alignment(wrap_text=True, vertical="center")
        if tip:
            c.comment = Comment(tip, "Séduisant")
        ws.column_dimensions[c.column_letter].width = w
    ws.row_dimensions[1].height = 42
    example = ["EXAMPLE", "Example: Nur Aisyah", "012-345 6789", "aisyah@example.com", "Beautician / Staff", "BK",
               "Senior Beautician", "Yes", "QI SHAN BK", "Senior Beauticians", "", "No", "", "01/03/2026",
               2400, 150, 14, 14, 60, 3, "Time-off only", "", 20000]
    for i, v in enumerate(example, start=1):
        c = ws.cell(row=2, column=i, value=v)
        c.font, c.fill, c.border = Font(name="Arial", size=10, italic=True, color="7A7A7A"), PatternFill("solid", fgColor=GREY), border
    rows = max(40, len(old_names) + 20)
    for r in range(3, 3 + rows):
        for i in range(1, len(COLUMNS) + 1):
            c = ws.cell(row=r, column=i)
            c.font, c.border, c.fill = font, border, PatternFill("solid", fgColor=FILL_ME)
        for col in (15, 16, 22, 23):
            ws.cell(row=r, column=col).number_format = "#,##0.00"
        ws.cell(row=r, column=14).number_format = "dd/mm/yyyy"
    for k, n in enumerate(old_names):
        ws.cell(row=3 + k, column=9, value=n)
    ws.freeze_panes = "C2"
    last = 2 + rows

    def dv(values, col):
        v = DataValidation(type="list", formula1='"' + ",".join(values) + '"', allow_blank=True)
        v.error, v.errorTitle = "Choose a value from the list.", "Not in the list"
        ws.add_data_validation(v)
        v.add(f"{col}3:{col}{last}")
    dv(list(ROLE_LABELS), "E")
    outlets = list(Outlet.objects.filter(is_active=True).values_list("code", flat=True))
    if outlets:
        dv(outlets, "F")
    dv(["Yes", "No"], "H")
    dv(["Yes", "No"], "L")
    dv(list(PAY_OPTIONS), "U")

    hw = wb.create_sheet("How to fill")
    lines = [
        ("Séduisant staff template", True),
        ("", False),
        ("1. Fill one row per staff member in the 'Staff' sheet, starting at row 3. Yellow cells are yours to fill.", False),
        ("2. Columns marked * are required. Hover over a header to see what to enter.", False),
        ("3. Row 2 is an example; it is skipped on import, so you can leave it.", False),
        ("4. 'Name in old system' is pre-filled with the consultant names found in your client list. Add the real "
         "name and details on the same row, so those clients are linked to her automatically.", False),
        ("5. Salaries are imported only when the Owner uploads the file; they are kept away from everyone else.", False),
        ("6. Upload the file in the console under Import Data (left menu). You'll see a preview before anything is saved.", False),
        ("7. Each new staff member gets a temporary password shown once after the import (or HQ sets one starting "
         "password for everyone in Users & roles). At first sign-in they choose their own password, then set "
         "up an authenticator app (Google/Microsoft Authenticator).", False),
        ("", False),
        ("Roles: HQ Admin (all outlets) · HR Admin (leave, entitlements, extra hours) · Outlet Manager (own outlet) · "
         "Front Desk · Beautician / Staff · Accounts (sales only, never salaries).", False),
    ]
    for r, (t, b) in enumerate(lines, start=1):
        c = hw.cell(row=r, column=1, value=t)
        c.font = Font(name="Arial", size=14 if b else 10, bold=b, color=INK)
        c.alignment = Alignment(wrap_text=True, vertical="top")
    hw.column_dimensions["A"].width = 120
    wb.move_sheet("How to fill", offset=-1)
    wb.active = 1
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- import
def _s(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _d(v, field):
    v = _s(v).replace(",", "")
    if not v:
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        raise ValueError(f"{field}: '{v}' is not a number")


def _date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    v = _s(v)
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def import_staff(raw, by, report):
    from compensation.models import MonthlyTarget, SalaryProfile
    from core.api import normalise_phone
    from people.models import Client, CommissionGroup, StaffProfile
    from workforce.models import ExtraHoursPermission, LeaveType
    from workforce.services import ensure_entitlements, set_entitlements

    ws = load_workbook(io.BytesIO(raw), data_only=True)["Staff"]
    head = [_s(c.value).rstrip(" *") for c in ws[1]]
    missing = [h for h in HEADERS if h not in head]
    if missing:
        raise ValueError("This isn't the current staff template (missing columns: " + ", ".join(missing) +
                         "). Download a fresh template from Import data.")
    ix = {h: head.index(h) for h in HEADERS}
    can_pay = by is not None and by.has_cap("payroll.manage")
    salary_skipped, passwords, linked, leads = 0, [], 0, []
    lt = {lt.code: lt.pk for lt in LeaveType.objects.all()}
    year = date.today().year
    for n, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        v = {h: row[ix[h]] if ix[h] < len(row) else None for h in HEADERS}
        name, code = _s(v["Full name"]), _s(v["Staff code"])
        if not name and not code:
            continue
        if code.upper() == "EXAMPLE" or name.lower().startswith("example"):
            continue
        try:
            if not (name and code and _s(v["Mobile number"]) and _s(v["Role"])):
                raise ValueError("staff code, full name, mobile number and role are required")
            role = ROLE_LABELS.get(_s(v["Role"])) or (_s(v["Role"]).upper() if _s(v["Role"]).upper() in Role.values else None)
            if role in (None, Role.CLIENT, Role.OWNER):
                raise ValueError(f"role '{_s(v['Role'])}' isn't one of: " + ", ".join(ROLE_LABELS))
            phone = normalise_phone(_s(v["Mobile number"]))
            if not 10 <= len(phone) <= 16:
                raise ValueError(f"mobile number '{_s(v['Mobile number'])}' doesn't look right")
            outlet = None
            if _s(v["Outlet code"]):
                outlet = Outlet.objects.filter(code=_s(v["Outlet code"]).upper()).first()
                if outlet is None:
                    raise ValueError(f"outlet '{_s(v['Outlet code'])}' doesn't exist (add it in Outlets first)")
            elif role in (Role.OUTLET_MANAGER, Role.FRONT_DESK, Role.STAFF):
                raise ValueError("outlet code is required for outlet staff")
            user = User.objects.filter(staff_code=code).first()
            clash = User.objects.filter(phone=phone).exclude(pk=getattr(user, "pk", None)).first()
            if clash and clash.role != Role.CLIENT:
                raise ValueError(f"{phone} already belongs to {clash.name}")
            if clash and clash.role == Role.CLIENT:
                # a client registered with this staff member's number: keep the client, free the login number
                clash.phone = f"~{clash.client.code}" if hasattr(clash, "client") else f"~c{clash.pk}"
                clash.save(update_fields=["phone"])
                if hasattr(clash, "client") and not clash.client.contact_phone:
                    Client.objects.filter(pk=clash.client.pk).update(contact_phone=phone)
                report["notes"].append(f"{phone} was also a client's number ({clash.name}); the staff member now uses "
                                       "it to sign in and the client keeps it as a contact number.")
            fields = dict(name=name, phone=phone, email=_s(v["Email"]), role=role, outlet=outlet)
            if user:
                from core import audit
                before = {k: (getattr(user, k).code if k == "outlet" and user.outlet else getattr(user, k)) for k in fields}
                for k, val in fields.items():
                    setattr(user, k, val)
                user.save()
                after = {k: (val.code if k == "outlet" and val else val) for k, val in fields.items()}
                if before != after:
                    audit.log("user.update", actor=by, entity="User", entity_id=user.pk, before=before,
                              after=after | {"via": "staff import"})
                report["updated"] += 1
            else:
                temp = secrets.token_urlsafe(9)
                user = User.objects.create_user(phone, temp, staff_code=code, **{k: val for k, val in fields.items() if k != "phone"})
                from core.api import set_starting_password
                set_starting_password(user, temp)
                user.save(update_fields=["password", "must_change_password", "password_expires_at"])
                passwords.append({"name": name, "phone": phone, "temporary_password": temp})
                from core import audit
                audit.log("user.create", actor=by, entity="User", entity_id=user.pk,
                          after={"name": name, "phone": phone, "role": role, "outlet": getattr(outlet, "code", None),
                                 "via": "staff import", "password_set": "temporary"})
                report["created"] += 1
            grp = CommissionGroup.objects.get_or_create(name=_s(v["Commission group"]))[0] if _s(v["Commission group"]) else None
            tl_rate = _d(v["Team-leader override %"], "Team-leader override %") or Decimal("0")
            sp, _ = StaffProfile.objects.update_or_create(user=user, defaults=dict(
                position=_s(v["Position"]), is_beautician=_s(v["Does treatments?"]).lower().startswith("y"),
                commission_group=grp, is_team_leader=_s(v["Is team leader?"]).lower().startswith("y"),
                tl_override_enabled=tl_rate > 0, tl_override_rate=tl_rate, joined=_date(v["Date joined"])))
            if _s(v["Team leader (staff code)"]):
                leads.append((sp, _s(v["Team leader (staff code)"]), n))
            ensure_entitlements(sp, year)
            items = [{"leave_type": lt[c], "days": _s(v[h])} for c, h in
                     (("AL", "Annual leave days"), ("MC", "Medical leave days"), ("HL", "Hospitalisation days"),
                      ("EL", "Emergency leave days")) if c in lt and _s(v[h])]
            if items:
                set_entitlements(sp, year, items, by=by)
            mode = PAY_OPTIONS.get(_s(v["Extra hours: pay option"]), "TIME_OFF_ONLY")
            ExtraHoursPermission.objects.update_or_create(staff=sp, defaults=dict(
                mode=mode, hourly_rate=_d(v["Extra-hours rate (RM/hour)"], "Extra-hours rate") if mode == "TIME_OFF_OR_PAY" else None))
            target = _d(v["Monthly sales target (RM)"], "Monthly sales target")
            if target:
                for m in range(date.today().month, 13):
                    MonthlyTarget.objects.update_or_create(staff=sp, year=year, month=m, defaults={"amount": target})
            basic = _d(v["Basic salary (RM)"], "Basic salary")
            if basic is not None:
                if can_pay:
                    SalaryProfile.objects.update_or_create(staff=sp, defaults=dict(
                        basic_salary=basic, fixed_allowance=_d(v["Fixed allowance (RM)"], "Fixed allowance") or Decimal("0"),
                        effective_from=_date(v["Date joined"]) or date(year, 1, 1)))
                else:
                    salary_skipped += 1
            old = _s(v["Name in old system"])
            if old:
                linked += Client.objects.filter(legacy_consultant__iexact=old, consultant__isnull=True).update(consultant=sp)
        except ValueError as e:
            report["skipped"] += 1
            report["problems"].append(f"Row {n} ({name or code}): {e}")
    for sp, lead_code, n in leads:
        lead = StaffProfile.objects.filter(user__staff_code=lead_code).first()
        if lead:
            sp.team_leader = lead
            sp.save(update_fields=["team_leader"])
        else:
            report["problems"].append(f"Row {n}: team leader '{lead_code}' not found")
    report["summary"] = {"staff": report["created"] + report["updated"], "clients_linked_to_consultant": linked}
    report["passwords"] = passwords
    if salary_skipped:
        report["notes"].append(f"{salary_skipped} salaries were not imported because only the Owner can set salaries. "
                               "Ask the Owner to upload the same file, or enter them in Payroll.")
    if passwords:
        report["notes"].append("New staff get a temporary password (listed below, shown only once). At first sign-in "
                               "each person chooses their own password, then sets up an authenticator app. Temporary "
                               "passwords stop working after 7 days. To give everyone the same starting password "
                               "instead, use Users & roles → Starting password.")
