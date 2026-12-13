"""Branded HTML and plain-text invoice delivery."""

import re
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid
from html import escape

from invoice_pdf import LOGO, PAYMENT_LABELS, euros, german_date


DEFAULT_INVOICE_SUBJECT = "Ihre neue Rechnung {rechnungsnummer}"
SUBJECT_PLACEHOLDERS = re.compile(r"\{(rechnungsnummer|firma|kunde|betrag)\}")
HEADER_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


def build_invoice_email(invoice, recipient, sender, pdf, *, sender_name="", subject_template=""):
    issuer = invoice["issuer"]
    company = issuer["legal_name"]
    number = invoice["number"]
    total = euros(invoice["total"])
    payment = invoice.get("payment")
    attachment = f"{number}.pdf"

    if payment:
        status = "Bezahlt"
        date_label = "Bezahlt am"
        payment_date = german_date(payment["paid_on"])
        method = PAYMENT_LABELS[payment["method"]]
        payment_note = "Vielen Dank für Ihre Zahlung."
    else:
        status = "Offen"
        date_label = "Fällig am"
        payment_date = german_date(invoice["due_date"])
        method = PAYMENT_LABELS[invoice["payment_method"]]
        payment_note = "Die Angaben zur Zahlung finden Sie in der beigefügten PDF-Rechnung."

    details = (
        ("Rechnungsnummer", number),
        ("Rechnungsbetrag", total),
        ("Zahlungsstatus", status),
        (date_label, payment_date),
        ("Zahlungsart", method),
    )
    office = f'{issuer["street"]} · {issuer["city"]}'
    contact = issuer["public_email"]
    intro = "Ihre Rechnung für die erbrachten Reinigungsleistungen finden Sie als PDF im Anhang."
    reply = "Bei Fragen können Sie direkt auf diese E-Mail antworten."

    msg = EmailMessage()
    msg["From"] = sender
    sender_address = msg["From"].addresses
    if len(sender_address) == 1 and sender_address[0].domain:
        display_name = HEADER_CONTROL.sub(" ", sender_name or company).strip()
        address = sender_address[0]
        msg.replace_header("From", Address(display_name, username=address.username, domain=address.domain))
    msg["To"] = recipient
    if contact:
        msg["Reply-To"] = contact
    values = {"rechnungsnummer": number, "firma": company,
              "kunde": invoice["customer_company"] or invoice["customer_name"], "betrag": total}
    subject = SUBJECT_PLACEHOLDERS.sub(lambda token: values[token[1]], subject_template or DEFAULT_INVOICE_SUBJECT)
    msg["Subject"] = HEADER_CONTROL.sub(" ", subject)

    detail_text = "\n".join(f"{label}: {value}" for label, value in details)
    signature = "\n".join(filter(None, (company, office, contact)))
    msg.set_content(f"Guten Tag,\n\n{intro}\n\n{detail_text}\n\n{payment_note}\n\n"
                    f"Anhang: {attachment}\n{reply}\n\nMit freundlichen Grüßen\n{signature}")

    rows = "".join(
        '<tr><th scope="row" align="left" style="padding:6px 12px 6px 0;font-weight:400;color:#425968;">'
        f'{escape(label)}</th><td align="right" style="padding:6px 0;color:#0b2c46;font-weight:700;">'
        f'{escape(value)}</td></tr>'
        for label, value in details
    )
    logo_cid = make_msgid(domain="cleanora-reinigung.de") if LOGO.is_file() else None
    brand = (
        f'<img src="cid:{logo_cid[1:-1]}" alt="{escape(company, quote=True)}" width="220" height="57" '
        'style="display:block;width:220px;max-width:100%;height:auto;border:0;color:#0b2c46;font-weight:700;">'
        if logo_cid else f'<strong style="font-size:21px;">{escape(company)}</strong>'
    )
    contact_line = (
        f'<br><a href="mailto:{escape(contact, quote=True)}" style="color:#08776b;">{escape(contact)}</a>'
        if contact else ""
    )

    msg.add_alternative(f"""<!doctype html>
<html lang="de">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Ihre Rechnung {escape(number)}</title>
</head>
<body style="margin:0;padding:0;background:#eff7f7;color:#0b2c46;font-family:Arial,Helvetica,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#eff7f7">
    <tr>
      <td align="center" style="padding:24px 12px;">
        <!--[if mso]><table role="presentation" width="600"><tr><td><![endif]-->
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#ffffff"
               style="max-width:600px;background:#ffffff;border:1px solid #d7e5e8;border-top:4px solid #08776b;border-radius:12px;">
          <tr><td style="padding:24px 24px 16px;">{brand}</td></tr>
          <tr>
            <td style="padding:0 24px 24px;font-size:16px;line-height:1.55;">
              <h1 style="margin:0 0 16px;font-size:26px;line-height:1.2;color:#0b2c46;">Ihre Rechnung</h1>
              <p style="margin:0 0 16px;">Guten Tag,</p>
              <p style="margin:0 0 18px;">{escape(intro)}</p>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#eff7f7"
                     style="background:#eff7f7;border:1px solid #d7e5e8;border-radius:8px;">
                <tr><td style="padding:12px 16px;">
                  <table aria-label="Rechnungsdaten" width="100%" cellspacing="0" cellpadding="0"
                         style="font-size:14px;line-height:1.4;">
                    {rows}
                  </table>
                </td></tr>
              </table>
              <p style="margin:18px 0 8px;">{escape(payment_note)}</p>
              <p style="margin:0 0 16px;font-size:14px;color:#425968;">Anhang&nbsp;·&nbsp;{escape(attachment)}</p>
              <p style="margin:0 0 16px;">{escape(reply)}</p>
              <p style="margin:0;">Mit freundlichen Grüßen<br><strong>{escape(company)}</strong></p>
            </td>
          </tr>
          <tr>
            <td style="padding:16px 24px;border-top:1px solid #d7e5e8;font-size:13px;line-height:1.55;color:#425968;">
              {escape(company)}<br>{escape(office)}{contact_line}
            </td>
          </tr>
        </table>
        <!--[if mso]></td></tr></table><![endif]-->
      </td>
    </tr>
  </table>
</body>
</html>""", subtype="html")
    if logo_cid:
        msg.get_body(preferencelist=("html",)).add_related(
            LOGO.read_bytes(), maintype="image", subtype="png",
            cid=logo_cid, disposition="inline", filename="cleanora-logo.png",
        )
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=attachment)
    return msg
