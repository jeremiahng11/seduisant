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


ZH = {"Payslip": "工资单", "Staff code": "员工编号", "Outlet": "分店", "EPF no": "EPF 号码", "SOCSO no": "SOCSO 号码",
      "Tax no": "税号", "Bank": "银行", "account ending": "账户尾号", "Earnings": "收入", "Deductions": "扣款",
      "Gross pay": "总薪资", "Total deductions": "扣款总额", "Net pay": "实发薪资",
      "Paid by the employer on top of your pay": "雇主在您薪资之外缴纳",
      "footer": "此工资单属私人文件。供款按照 EPF 第三附表及 PERKESO 供款表（SOCSO、LINDUNG 24 Jam、EIS）计算。"}


def render(slip, lang="en"):
    zh = lang == "zh"
    from core.i18n import tr
    L = (lambda k: ZH.get(k, k)) if zh else (lambda k: k)
    month = f"{slip.year}年{slip.month}月" if zh else f"{calendar.month_name[slip.month]} {slip.year}"
    u = slip.staff.user
    sal = getattr(slip.staff, "salary", None)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"Payslip {calendar.month_name[slip.month]} {slip.year}",
                            author="Séduisant")
    base = ParagraphStyle("b", fontName="Sed", fontSize=10, leading=14, textColor=INK)
    small = ParagraphStyle("s", parent=base, fontSize=8.5, leading=11.5, textColor=GREY)
    h1 = ParagraphStyle("h1", parent=base, fontName="Sed" if zh else "Helvetica-Bold", fontSize=20, leading=24)
    right = ParagraphStyle("r", parent=base, alignment=2)
    story = [P("<b>Séduisant</b>", ParagraphStyle("brand", parent=base, fontSize=13, textColor=BRONZE)),
             P(f"<b>{L('Payslip')} · {month}</b>", h1), Spacer(1, 8)]
    info = [[P(f"<b>{E(u.name)}</b>", base), P(f"{L('Staff code')}: {E(u.staff_code or '—')}", right)],
            [P(f"{L('Outlet')}: {E(getattr(u.outlet, 'name', 'HQ'))}", small),
             P(f"{L('EPF no')}: {E(getattr(sal, 'epf_no', '') or '—')} · {L('SOCSO no')}: {E(getattr(sal, 'socso_no', '') or '—')}", small)],
            [P(f"{L('Tax no')}: {E(getattr(sal, 'tax_no', '') or '—')}", small),
             P(f"{L('Bank')}: {E(getattr(sal, 'bank_name', '') or '—')}"
               + (f" ({L('account ending')} {E(sal.bank_account_last4)})" if sal and sal.bank_account_last4 else ""), small)]]
    t = Table(info, colWidths=[90 * mm, 84 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story += [t, Spacer(1, 10)]

    def block(title, kind, sign=1):
        rows = [[P(f"<b>{L(title)}</b>", base), ""]]
        total = Decimal("0")
        for ln in slip.lines:
            if ln.get("type") == kind:
                amt = Decimal(ln["amount"]) * sign
                total += amt
                rows.append([P(E(tr(ln["label"], lang)), base), P(_rm(amt), right)])
        return rows, total

    earn, g = block("Earnings", "earning")
    ded, d = block("Deductions", "deduction")
    earn.append([P(f"<b>{L('Gross pay')}</b>", base), P(f"<b>{_rm(slip.gross)}</b>", right)])
    ded.append([P(f"<b>{L('Total deductions')}</b>", base), P(f"<b>{_rm(slip.deductions)}</b>", right)])
    for rows in (earn, ded):
        t = Table(rows, colWidths=[120 * mm, 54 * mm])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), BLUSH), ("LINEBELOW", (0, -2), (-1, -2), 0.5, GREY),
                               ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        story += [t, Spacer(1, 8)]
    net = Table([[P(f"<b>{L('Net pay')}</b>", ParagraphStyle("n", parent=base, fontSize=13)),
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
    story.append(P(L("footer") if zh else "This payslip is private. Contributions follow the EPF Third Schedule and the "
                   "PERKESO contribution tables (SOCSO, LINDUNG 24 Jam, EIS).", small))
    doc.build(story)
    return buf.getvalue()
