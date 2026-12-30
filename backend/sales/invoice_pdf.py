"""Printable A4 invoice (PDF). Uses the outlet's details; works for any invoice the viewer is allowed to see."""
import io
from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape as E

import os
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.fonts import addMapping

# Latin + Chinese in one embedded (subset) font, so client and treatment names in Chinese print correctly.
_FONT = os.path.join(os.path.dirname(__file__), "fonts", "SeduisantCJK.ttf")
if "Sed" not in pdfmetrics.getRegisteredFontNames():
    pdfmetrics.registerFont(TTFont("Sed", _FONT))
    for bold in (0, 1):
        for italic in (0, 1):
            addMapping("Sed", bold, italic, "Sed")

INK = colors.HexColor("#2B3238")
BRONZE = colors.HexColor("#8D571F")
BLUSH = colors.HexColor("#F6EDE8")
GREY = colors.HexColor("#6B7075")


import re as _re

_B = _re.compile(r"<b>(.*?)</b>", _re.S)


def _bold(m):
    """Latin text gets real bold; text with Chinese stays in the embedded font (no bold weight there)."""
    t = m.group(1)
    return f'<font name="Helvetica-Bold">{t}</font>' if all(ord(ch) < 0x2E80 for ch in t) else t


def P(text, style):
    return Paragraph(_B.sub(_bold, text), style)


def _money(v, cur):
    return f"{cur} {Decimal(v):,.2f}"


def render(inv):
    cur = "RM" if inv.currency == "MYR" else ("S$" if inv.currency == "SGD" else inv.currency)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=f"Invoice {inv.code}", author="Séduisant")
    base = ParagraphStyle("b", fontName="Sed", fontSize=10, leading=14, textColor=INK)
    small = ParagraphStyle("s", parent=base, fontSize=9, leading=12, textColor=GREY)
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=INK)
    right = ParagraphStyle("r", parent=base, alignment=2)
    o = inv.outlet
    story = []
    from sales import invoice_settings as IS
    brand = Paragraph("SÉDUISANT", ParagraphStyle("brand", parent=h1, textColor=BRONZE, fontSize=18))
    lb = IS.logo_bytes()
    if lb:
        from reportlab.lib.utils import ImageReader
        from reportlab.platypus import Image as RLImage
        try:
            iw, ih = ImageReader(io.BytesIO(lb)).getSize()
            h = 16 * mm
            w = min(iw * h / ih, 70 * mm)
            brand = RLImage(io.BytesIO(lb), width=w, height=ih * w / iw)
            brand.hAlign = "LEFT"
        except Exception:
            pass
    head = Table([[brand,
                   Paragraph("INVOICE", ParagraphStyle("inv", parent=h1, alignment=2))],
                  [Paragraph(f"{E(o.name)}<br/>{E(o.address or '').replace(chr(10), '<br/>')}", small),
                   P(f"<b>{inv.code}</b><br/>Issued {timezone.localtime(inv.created_at):%d %b %Y}"
                             + (f"<br/>Due {inv.due_date:%d %b %Y}" if inv.due_date else ""), right)]],
                 colWidths=[100 * mm, 74 * mm])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [head, Spacer(1, 8 * mm)]
    c = inv.client
    bill = "Walk-in client" if c is None else (
        f"<b>{E(c.user.name)}</b><br/>Member {E(c.code)}"
        + (f"<br/>{c.user.phone}" if c.user.phone and not c.user.phone.startswith("~") else
           (f"<br/>{c.contact_phone}" if c.contact_phone else "")))
    story += [Paragraph("BILL TO", ParagraphStyle("lbl", parent=small, fontName="Helvetica-Bold")),
              P(bill, base), Spacer(1, 7 * mm)]
    rows = [["Item", "Qty", "Unit price", "Amount"]]
    for l in inv.lines.all():
        name = E(l.item.name) + (f"<br/><font size=8 color='#6B7075'>{E(l.description)}</font>"
                              if l.description and l.item_type != "CUSTOM" else "")
        if l.discount_percent and l.list_price and l.discount_percent > 0:
            name += (f"<br/><font size=8 color='#6B7075'>{_money(l.list_price, cur)} less "
                     f"{l.discount_percent.normalize():f}% discount</font>")
        rows.append([Paragraph(name, base), str(l.qty), _money(l.unit_price, cur), _money(l.amount, cur)])
    if inv.rounding:
        rows.append(["", "", P("Rounding", right), P(_money(inv.rounding, cur), right)])
    rows.append(["", "", P("<b>Total</b>", right), P(f"<b>{_money(inv.total, cur)}</b>", right)])
    if inv.refunded:
        rows.append(["", "", Paragraph("Refunded", right), Paragraph(_money(inv.refunded, cur), right)])
    t = Table(rows, colWidths=[96 * mm, 14 * mm, 32 * mm, 32 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (1, 1), (-1, -1), "Sed"), ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 1), (-1, -3), 0.4, colors.HexColor("#E6DCD5")),
        ("BACKGROUND", (0, len(rows) - (2 if inv.refunded else 1)), (-1, len(rows) - (2 if inv.refunded else 1)), BLUSH),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [t, Spacer(1, 8 * mm)]
    if inv.status == "PAID":
        status = (f"<font color='#2E7D4F'><b>PAID</b></font> on {timezone.localtime(inv.paid_at):%d %b %Y}"
                  + (f" by {', '.join(dict.fromkeys(p.label for p in inv.payments.select_related('payment_type').exclude(method='PACKAGE')))}"
                     if inv.payments.exists() else (f" by {inv.payment_method.title()}" if inv.payment_method else ""))
                  + ". Thank you.")
    elif inv.status == "VOID":
        status = "<font color='#A4452C'><b>CANCELLED</b></font>. Nothing to pay."
    else:
        status = ("<b>How to pay:</b> open the Séduisant app, go to <b>Me → Invoices</b> and tap <b>Pay</b>, "
                  "or pay at the front desk of any Séduisant outlet quoting " + inv.code + ".")
    story.append(P(status, base))
    if inv.notes:
        story += [Spacer(1, 4 * mm), P(f"<b>Notes:</b> {E(inv.notes)}", base)]
    ei = inv.einvoice if inv.einvoice_id else None
    if ei and ei.status == "VALID" and ei.kind == "INDIVIDUAL" and ei.uuid:
        story += [Spacer(1, 8 * mm), _einvoice_block(ei, base, small)]
    t = IS.terms()
    if t:
        story += [Spacer(1, 8 * mm), P("<b>Terms &amp; Conditions</b>", small),
                  Paragraph(E(t).replace("\n", "<br/>"), ParagraphStyle("tc", parent=small, fontSize=8, leading=10.5))]
    story += [Spacer(1, 10 * mm), Paragraph("This is a computer-generated invoice; no signature is required.", small)]
    doc.build(story)
    return buf.getvalue()


def _einvoice_block(ei, base, small):
    """LHDN validation details and the QR code that opens the validated e-Invoice on MyInvois."""
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from sales.myinvois import share_link
    link = share_link(ei.uuid, ei.long_id)
    qr = QrCodeWidget(link)
    x1, y1, x2, y2 = qr.getBounds()
    size = 30 * mm
    d = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    d.add(qr)
    when = timezone.localtime(ei.validated_at).strftime("%d %b %Y %H:%M") if ei.validated_at else ""
    text = P(f"<b>LHDN e-Invoice</b><br/>e-Invoice no. {E(ei.code)}<br/>UUID {E(ei.uuid)}<br/>"
             f"Validated {when}<br/><font size=8 color='#6B7075'>Scan to check on MyInvois</font>", small)
    t = Table([[d, text]], colWidths=[34 * mm, 140 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor("#E6DCD5")),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t
