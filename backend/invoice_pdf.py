"""Cleanora A4 invoices with printable and scannable payment details."""

from datetime import date
from html import escape
from io import BytesIO
from pathlib import Path

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing, Rect
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

PAYMENT_LABELS = {"cash": "Barzahlung", "bank": "SEPA-Überweisung", "link": "Online-Zahlung"}
NAVY = colors.HexColor("#0B2C46")
TEAL = colors.HexColor("#08776B")
MUTED = colors.HexColor("#425968")
LINE = colors.HexColor("#D7E5E8")
PALE = colors.HexColor("#EFF7F7")
MARGIN = 42
WIDTH = A4[0] - 2 * MARGIN - 12
LOGO = Path(__file__).resolve().parents[1] / "frontend/public/logo-standard.png"

FONT, BOLD = "Helvetica", "Helvetica-Bold"
font_dir = Path("/usr/share/fonts/truetype/dejavu")
if all((font_dir / filename).is_file() for filename in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")):
    FONT, BOLD = "CleanoraSans", "CleanoraSansBold"
    pdfmetrics.registerFont(TTFont(FONT, str(font_dir / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont(BOLD, str(font_dir / "DejaVuSans-Bold.ttf")))


def euros(cents):
    amount = f"{cents // 100:,}".replace(",", ".")
    return f"{amount},{cents % 100:02d} EUR"


def german_date(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y")


def epc_payload(invoice):
    bank = invoice["bank"]
    amount = invoice["total"]
    return "\n".join(("BCD", "002", "1", "SCT", bank["bic"], bank["holder"], bank["iban"],
                      f"EUR{amount // 100}.{amount % 100:02d}", "", "", invoice["number"]))


def _p(text, *, size=10, color=NAVY, bold=False, right=False, markup=False):
    style = ParagraphStyle(
        "invoice", fontName=BOLD if bold else FONT, fontSize=size, leading=size * 1.45,
        textColor=color, alignment=TA_RIGHT if right else 0, splitLongWords=True,
    )
    body = text if markup else escape(str(text)).replace("\n", "<br/>")
    return Paragraph(body, style)


def _table(rows, widths, *, cls=Table, repeat=0, extra=()):
    table = cls(rows, colWidths=widths, repeatRows=repeat, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        *extra,
    ]))
    return table


def _payment(invoice):
    payment = invoice["payment"]
    if payment:
        return [_p("ZAHLUNG ERHALTEN", size=9, bold=True, color=TEAL), Spacer(1, 4),
                _p(f"Bezahlt am {german_date(payment['paid_on'])} · {PAYMENT_LABELS[payment['method']]}")]
    method = invoice["payment_method"]
    heading = [_p("ZAHLUNG", size=9, bold=True, color=TEAL), Spacer(1, 4),
               _p(f"Fällig am {german_date(invoice['due_date'])} · {PAYMENT_LABELS[method]}", bold=True)]
    if method == "cash":
        return heading + [_p("Bitte begleichen Sie den Betrag in bar.")]
    if method == "link":
        url = invoice["payment_url"]
        return heading + [Spacer(1, 5), _p(
            f'<link href="{escape(url, quote=True)}" color="#08776B"><u>Rechnung online bezahlen</u></link>',
            bold=True, markup=True,
        ), _p(url, size=8, color=MUTED)]

    bank = invoice["bank"]
    iban = " ".join(bank["iban"][i:i + 4] for i in range(0, len(bank["iban"]), 4))
    details = [f"Empfänger: {bank['holder']}", f"IBAN: {iban}"]
    if bank["bic"]:
        details.append(f"BIC: {bank['bic']}")
    details.extend((f"Betrag: {euros(invoice['total'])}", f"Verwendungszweck: {invoice['number']}"))
    qr_size = 100
    qr = Drawing(qr_size, qr_size)
    qr.add(Rect(0, 0, qr_size, qr_size, fillColor=colors.white, strokeColor=None))
    qr.add(QrCodeWidget(epc_payload(invoice), barLevel="M", barBorder=4, barWidth=qr_size, barHeight=qr_size))
    content = heading + [Spacer(1, 5), _p("\n".join(details), size=9),
                         Spacer(1, 4), _p("QR-Code in der Banking-App scannen und die Daten vor der Freigabe prüfen.",
                                            size=8, color=MUTED)]
    return [_table([[content, qr]], [WIDTH - 112, 112], extra=[
        ("BACKGROUND", (0, 0), (-1, -1), PALE),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("LEFTPADDING", (1, 0), (1, 0), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ])]


def build_invoice_pdf(invoice, *, preview=False):
    output = BytesIO()
    issuer = invoice["issuer"]
    number = "TEST · KEINE ZAHLUNG" if preview else invoice["number"]
    heading = "TESTRECHNUNG" if preview else "RECHNUNG"
    doc = SimpleDocTemplate(
        output, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=44, bottomMargin=88,
        title="Cleanora Testrechnung" if preview else f"Rechnung {number}", author=issuer["legal_name"],
    )
    sender = " · ".join((issuer["legal_name"], issuer["street"], issuer["city"]))
    recipient = "\n".join(filter(None, (invoice["customer_company"], invoice["customer_name"],
        invoice["customer_street"], invoice["customer_city"], invoice["customer_country"])))
    period = german_date(invoice["service_from"])
    if invoice["service_to"] and invoice["service_to"] != invoice["service_from"]:
        period += f" – {german_date(invoice['service_to'])}"

    logo = Image(str(LOGO), width=198, height=198 * 307 / 1181) if LOGO.is_file() else _p(
        issuer["legal_name"], size=17, bold=True, color=TEAL,
    )
    story = [
        _table([[logo, [_p(heading, size=23, bold=True, right=True), _p(number, size=11, color=TEAL, right=True)]]],
               [WIDTH * 0.53, WIDTH * 0.47]),
        Spacer(1, 26),
        _p(sender, size=8, color=MUTED),
        Spacer(1, 6),
        _table([[[_p(recipient), Spacer(1, 4)], [
            _p(f"Rechnungsdatum: {german_date(invoice['issued_on'])}", right=True),
            _p(f"Leistungszeitraum: {period}", right=True),
        ]]], [WIDTH * 0.50, WIDTH * 0.50]),
    ]
    if invoice["service_address"]:
        story.extend([Spacer(1, 10), _p(f"Leistungsort: {invoice['service_address']}", color=MUTED)])
    story.append(Spacer(1, 21))

    headings = ["Pos.", "Leistung", "Menge", "Einzelpreis", "Betrag"]
    rows = [[_p(label, size=9, color=colors.white, bold=True, right=i > 1) for i, label in enumerate(headings)]]
    for index, item in enumerate(invoice["items"], start=1):
        description = [_p(item["description"], size=9)]
        unit_price = [_p(euros(item["unit_price"]), size=9, right=True)]
        if item.get("duration_minutes") is not None:
            hours, minutes = divmod(item["duration_minutes"], 60)
            quantity = f"{hours}:{minutes:02d} Std."
            unit_price.append(_p("je Std.", size=8, color=MUTED, right=True))
            if item.get("start_time"):
                overnight = " (Folgetag)" if item["end_time"] < item["start_time"] else ""
                description.append(_p(f"{item['start_time']}–{item['end_time']} Uhr{overnight}", size=8, color=MUTED))
        else:
            quantity = f"{item['quantity'].replace('.', ',')} {item['unit']}"
        rows.append([
            _p(index, size=9), description, _p(quantity, size=9, right=True),
            unit_price, _p(euros(item["total"]), size=9, right=True),
        ])
    story.append(_table(rows, [42, WIDTH - 287, 75, 85, 85], cls=LongTable, repeat=1, extra=[
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))

    totals = []
    if invoice["discount"]:
        totals.extend([("Zwischensumme", euros(invoice["subtotal"])), ("Rabatt", f"−{euros(invoice['discount'])}")])
    if invoice["tax_mode"] == "standard":
        totals.extend([("Nettobetrag", euros(invoice["net"])), ("Umsatzsteuer 19 %", euros(invoice["vat"]))])
    totals.append(("Rechnungsbetrag", euros(invoice["total"])))
    amounts = [
        [_p(label, size=10, right=True, bold=index == len(totals) - 1),
         _p(value, size=12 if index == len(totals) - 1 else 10, right=True, bold=index == len(totals) - 1)]
        for index, (label, value) in enumerate(totals)
    ]
    totals_table = _table(amounts, [WIDTH - 123, 123], extra=[
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("LINEABOVE", (0, -1), (-1, -1), 0.6, LINE),
    ])
    summary = [Spacer(1, 10), totals_table]
    if invoice["tax_mode"] == "small_business":
        summary.extend([Spacer(1, 5), _p("Steuerbefreiung für Kleinunternehmer gemäß § 19 UStG.", size=9, color=MUTED)])
    story.append(KeepTogether(summary))
    if invoice["notes"]:
        story.extend([Spacer(1, 12), _p(invoice["notes"], color=MUTED)])
    if preview:
        story.extend([Spacer(1, 16), _p("Nur zur Vorschau. Dieses Dokument enthält keine Zahlungsaufforderung.", bold=True)])
    else:
        story.append(KeepTogether([Spacer(1, 16), *_payment(invoice)]))

    def decorate(canvas, page):
        canvas.setFillColor(TEAL)
        canvas.rect(MARGIN + 6, A4[1] - 34, WIDTH, 3, stroke=0, fill=1)
        canvas.setStrokeColor(LINE)
        canvas.line(MARGIN + 6, 70, A4[0] - MARGIN - 6, 70)
        left = "\n".join((issuer["legal_name"], f"Inhaber: {issuer['owner_name']}",
                           f"{issuer['street']} · {issuer['city']}"))
        contact = "\n".join(filter(None, (issuer["public_email"], issuer["phone"],
                            f"{issuer['tax_label']}: {issuer['tax_id']}")))
        page_label = f"{number}\nSeite {page.page}"
        footer = _table([[_p(left, size=7.5, color=MUTED), _p(contact, size=7.5, color=MUTED),
                          _p(page_label, size=7.5, color=MUTED, right=True)]], [WIDTH * .41, WIDTH * .36, WIDTH * .23])
        _, height = footer.wrap(WIDTH, 54)
        footer.drawOn(canvas, MARGIN + 6, 62 - height)

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()
