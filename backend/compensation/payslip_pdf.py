"""Printable A4 payslip (PDF) with EPF, SOCSO, LINDUNG 24 Jam, EIS and PCB, and the employer's contributions."""
import calendar
import io
from decimal import Decimal

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape as E

from sales.invoice_pdf import BLUSH, BRONZE, GREY, INK, P   # registers the Latin + Chinese font "Sed"


def _rm(v):
    return f"RM {Decimal(v):,.2f}"


def render(slip):
    u = slip.staff.user
    sal = getattr(slip.staff, "salary", None)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"Payslip {calendar.month_name[slip.month]} {slip.year}",
                            author="Séduisant")
    base = ParagraphStyle("b", fontName="Sed", fontSize=10, leading=14, textColor=INK)
    small = ParagraphStyle("s", parent=base, fontSize=8.5, leading=11.5, textColor=GREY)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=20, leading=24)
    right = ParagraphStyle("r", parent=base, alignment=2)
    story = [P("<b>Séduisant</b>", ParagraphStyle("brand", parent=base, fontSize=13, textColor=BRONZE)),
             P(f"<b>Payslip · {calendar.month_name[slip.month]} {slip.year}</b>", h1), Spacer(1, 8)]
    info = [[P(f"<b>{E(u.name)}</b>", base), P(f"Staff code: {E(u.staff_code or '—')}", right)],
            [P(f"Outlet: {E(getattr(u.outlet, 'name', 'HQ'))}", small),
             P(f"EPF no: {E(getattr(sal, 'epf_no', '') or '—')} · SOCSO no: {E(getattr(sal, 'socso_no', '') or '—')}", small)],
            [P(f"Tax no: {E(getattr(sal, 'tax_no', '') or '—')}", small),
             P(f"Bank: {E(getattr(sal, 'bank_name', '') or '—')}"
               + (f" (account ending {E(sal.bank_account_last4)})" if sal and sal.bank_account_last4 else ""), small)]]
    t = Table(info, colWidths=[90 * mm, 84 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [t, Spacer(1, 10)]

    def block(title, kind, sign=1):
        rows = [[P(f"<b>{title}</b>", base), ""]]
        total = Decimal("0")
        for ln in slip.lines:
            if ln.get("type") == kind:
                amt = Decimal(ln["amount"]) * sign
                total += amt
                rows.append([P(E(ln["label"]), base), P(_rm(amt), right)])
        return rows, total

    earn, g = block("Earnings", "earning")
    ded, d = block("Deductions", "deduction")
    earn.append([P("<b>Gross pay</b>", base), P(f"<b>{_rm(slip.gross)}</b>", right)])
    ded.append([P("<b>Total deductions</b>", base), P(f"<b>{_rm(slip.deductions)}</b>", right)])
    for rows in (earn, ded):
        t = Table(rows, colWidths=[120 * mm, 54 * mm])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BLUSH), ("LINEBELOW", (0, -2), (-1, -2), 0.5, GREY),
                               ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story += [t, Spacer(1, 8)]
    net = Table([[P("<b>Net pay</b>", ParagraphStyle("n", parent=base, fontSize=13)),
                  P(f"<b>{_rm(slip.net)}</b>", ParagraphStyle("nr", parent=right, fontSize=13))]],
                colWidths=[120 * mm, 54 * mm])
    net.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BLUSH), ("TOPPADDING", (0, 0), (-1, -1), 8),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [net, Spacer(1, 12)]
    emp, _ = block("Paid by the employer on top of your pay", "employer")
    if len(emp) > 1:
        t = Table(emp, colWidths=[120 * mm, 54 * mm])
        t.setStyle(TableStyle([("TEXTCOLOR", (0, 0), (-1, -1), GREY), ("TOPPADDING", (0, 0), (-1, -1), 3),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        story += [t, Spacer(1, 10)]
    story.append(P("This payslip is private. Contributions follow the EPF Third Schedule and the PERKESO contribution "
                   "tables (SOCSO, LINDUNG 24 Jam, EIS).", small))
    doc.build(story)
    return buf.getvalue()
