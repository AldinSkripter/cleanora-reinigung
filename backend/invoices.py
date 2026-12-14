"""Authenticated issuance, delivery and payment recording for Cleanora invoices."""

import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from tempfile import SpooledTemporaryFile
from typing import Annotated, Literal
from uuid import UUID
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, StringConstraints, ValidationError, model_validator
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from invoice_email import DEFAULT_INVOICE_SUBJECT, build_invoice_email
from invoice_pdf import build_invoice_pdf

logger = logging.getLogger(__name__)
BERLIN = ZoneInfo("Europe/Berlin")
MAX_INVOICE_SEQUENCE = 99_999_999
INVOICE_NUMBER_PATTERN = r"^RE-CL-\d{4}-(?:A-)?[0-9]{8}$"
PAYMENT_METHOD = Literal["cash", "bank", "link"]
TAX_MODE = Literal["small_business", "standard"]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Money = Annotated[Decimal, Field(ge=0, le=9999999, decimal_places=2, allow_inf_nan=False)]
EEA = set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IS IE IT LV LI LT LU MT NL NO PL PT RO SK SI ES SE".split())


class InvoiceModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class BillingSettings(InvoiceModel):
    tax_mode: TAX_MODE | None = None
    tax_number: str = Field(default="", max_length=40, pattern=r"^[A-Za-z0-9 /-]*$")
    bank_holder: str = Field(default="", max_length=70, pattern=r"^[^\x00-\x1f\x7f]*$")
    iban: str = Field(default="", max_length=42, pattern=r"^[A-Za-z0-9 ]*$")
    bic: str = Field(default="", max_length=11, pattern=r"^([A-Za-z]{6}[A-Za-z0-9]{2}([A-Za-z0-9]{3})?)?$")
    due_days: int = Field(default=14, ge=0, le=365)
    email_sender_name: str = Field(default="", max_length=100, pattern=r"^[^\x00-\x1f\x7f]*$")
    email_subject: str = Field(default=DEFAULT_INVOICE_SUBJECT, max_length=160, pattern=r"^[^\x00-\x1f\x7f]*$")

    @model_validator(mode="after")
    def normalize_bank(self):
        self.iban = self.iban.replace(" ", "").upper()
        self.bic = self.bic.upper()
        if self.iban:
            valid = re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", self.iban)
            digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in self.iban[4:] + self.iban[:4])
            if not valid or int(digits) % 97 != 1 or not 2 <= int(self.iban[2:4]) <= 98:
                raise ValueError("Bitte eine gültige IBAN eingeben.")
            if self.iban.startswith("DE") and not re.fullmatch(r"DE[0-9]{20}", self.iban):
                raise ValueError("Eine deutsche IBAN muss 22 Stellen haben.")
            if not self.bank_holder or (self.iban[:2] not in EEA and not self.bic):
                raise ValueError("Bitte Kontoinhaber und bei Bedarf den BIC hinterlegen.")
            if self.bic and self.bic[4:6] != self.iban[:2]:
                raise ValueError("Die Länderkennung von IBAN und BIC muss übereinstimmen.")
        return self


ClockTime = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


def clock_minutes(value):
    hours, minutes = map(int, value.split(":"))
    return hours * 60 + minutes


class InvoiceItem(InvoiceModel):
    description: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    quantity: Annotated[Decimal, Field(gt=0, le=10000, decimal_places=2, allow_inf_nan=False)] | None = None
    unit: Literal["Std.", "Pauschale", "Stk.", "m²", "Einsatz"]
    unit_price: Money
    duration_minutes: int | None = Field(default=None, strict=True, ge=1, le=600000)
    start_time: ClockTime | None = None
    end_time: ClockTime | None = None

    @model_validator(mode="after")
    def check_time_entry(self):
        has_range = self.start_time is not None or self.end_time is not None
        has_duration = self.duration_minutes is not None
        if has_range or has_duration:
            if self.unit != "Std." or self.quantity is not None or (has_range and has_duration):
                raise ValueError("Für Stundenpositionen entweder Arbeitszeit von/bis oder eine Dauer angeben.")
            if has_range and (not self.start_time or not self.end_time or self.start_time == self.end_time):
                raise ValueError("Bitte unterschiedliche Uhrzeiten für Beginn und Ende eingeben.")
        elif self.quantity is None:
            raise ValueError("Bitte Arbeitszeit oder Menge eingeben.")
        return self

    @property
    def work_minutes(self):
        if self.start_time and self.end_time:
            return (clock_minutes(self.end_time) - clock_minutes(self.start_time)) % (24 * 60)
        return self.duration_minutes


class InvoiceInput(InvoiceModel):
    request_id: UUID
    customer_name: ShortText
    customer_company: str = Field(default="", max_length=120)
    customer_street: ShortText
    customer_city: ShortText
    customer_country: ShortText = "Deutschland"
    customer_email: EmailStr | None = None
    service_from: date
    service_to: date | None = None
    service_address: str = Field(default="", max_length=200)
    items: list[InvoiceItem] = Field(min_length=1, max_length=50)
    discount: Money = Decimal(0)
    due_date: date | None = None
    payment_method: PAYMENT_METHOD
    payment_url: Annotated[HttpUrl, Field(max_length=512)] | None = None
    paid_on: date | None = None
    notes: str = Field(default="", max_length=600)

    @model_validator(mode="after")
    def check_payment_and_dates(self):
        if self.service_to and self.service_to < self.service_from:
            raise ValueError("Das Ende des Leistungszeitraums muss am oder nach dem Beginn liegen.")
        if self.payment_url and (
            self.payment_url.scheme != "https" or self.payment_url.username or self.payment_url.password
        ):
            raise ValueError("Bitte einen HTTPS-Zahlungslink ohne Zugangsdaten eingeben.")
        if self.payment_method != "link" and self.payment_url:
            raise ValueError("Der Zahlungslink gehört zur Zahlungsart Online-Zahlungslink.")
        return self


class PaymentInput(InvoiceModel):
    method: PAYMENT_METHOD
    paid_on: date


class NumberingInput(InvoiceModel):
    year: int = Field(strict=True, ge=1900, le=9998)
    next_number: int = Field(strict=True, ge=1, le=MAX_INVOICE_SEQUENCE)


class ArchiveInput(InvoiceModel):
    archived: bool = Field(strict=True)


class DeleteInput(InvoiceModel):
    number: Annotated[str, StringConstraints(pattern=INVOICE_NUMBER_PATTERN)]
    retention_confirmed: Literal[True]


class DeliveryInput(InvoiceModel):
    to: EmailStr | None = None


def validated(model, data):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        error = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        field = ".".join(map(str, error["loc"]))
        message = error["msg"].removeprefix("Value error, ")
        raise HTTPException(422, f"{field}: {message}" if field else message) from None


def berlin_today():
    return datetime.now(BERLIN).date()


def as_cents(amount):
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def invoice_amounts(form, tax_mode):
    items = []
    for item in form.items:
        price = as_cents(item.unit_price)
        line = {"description": item.description, "unit": item.unit, "unit_price": price}
        minutes = item.work_minutes
        if minutes is not None:
            # One rounding step after multiplying the hourly price by the exact minutes.
            line.update(duration_minutes=minutes, total=(minutes * price + 30) // 60)
            if item.start_time:
                line.update(start_time=item.start_time, end_time=item.end_time)
        else:
            line.update(quantity=format(item.quantity.normalize(), "f"),
                        total=as_cents(item.quantity * item.unit_price))
        items.append(line)
    subtotal = sum(item["total"] for item in items)
    discount = as_cents(form.discount)
    if not discount < subtotal <= 999999999:
        raise HTTPException(422, "Der Betrag nach Abzug des Rabatts muss positiv sein. Der Nettobetrag darf 9.999.999,99 EUR nicht überschreiten.")
    net = subtotal - discount
    vat = (net * 19 + 50) // 100 if tax_mode == "standard" else 0
    return {"items": items, "subtotal": subtotal, "discount": discount, "net": net, "vat": vat, "total": net + vat}


def issuer_from(site, settings):
    issuer = {key: site[key].strip() for key in ("legal_name", "owner_name", "street", "city", "public_email", "phone", "ust_id")}
    vat_id = issuer.pop("ust_id")
    issuer["tax_id"] = vat_id or settings.tax_number
    issuer["tax_label"] = "USt-IdNr." if vat_id else "Steuernummer"
    if not all(issuer[key] for key in ("legal_name", "owner_name", "street", "city", "tax_id")) or issuer["street"] == "Musterstraße 12":
        raise HTTPException(422, "Bitte zuerst vollständige Firmendaten und eine Steuernummer oder USt-IdNr. hinterlegen.")
    if not settings.tax_mode:
        raise HTTPException(422, "Bitte zuerst die Besteuerung in den Rechnungseinstellungen auswählen.")
    return issuer


def summary(invoice, *, details=False):
    result = {
        "id": invoice["_id"],
        "number": invoice["number"],
        "customer_name": invoice["customer_name"],
        "customer_company": invoice["customer_company"],
        "customer_email": invoice["customer_email"],
        "issued_on": invoice["issued_on"],
        "due_date": invoice["due_date"],
        "payment_method": invoice["payment_method"],
        "payment": invoice.get("payment"),
        "total": invoice["total"],
        "sent_at": invoice.get("sent_at"),
        "sent_to": invoice.get("sent_to"),
        "archived_at": invoice.get("archived_at"),
    }
    if details:
        result.update({key: invoice[key] for key in ("customer_street", "customer_city", "customer_country",
                       "service_from", "service_to", "service_address", "items", "discount", "notes",
                       "tax_mode", "subtotal", "net", "vat", "payment_url")})
    return result


async def create_invoice_indexes(db):
    await db.invoices.create_index("number", unique=True)


def production_number_prefix(year):
    return f"RE-CL-{year:04d}-A-"


def invoice_router(db, get_admin, get_site_settings, get_email_settings, send_smtp_message):
    router = APIRouter(prefix="/admin/invoices", dependencies=[Depends(get_admin)])

    async def billing_settings():
        doc = await db.settings.find_one({"_id": "invoices"}, {"_id": 0}) or {}
        return BillingSettings.model_validate(doc)

    async def invoice_by_id(invoice_id):
        invoice = await db.invoices.find_one({"_id": str(invoice_id), "removed": {"$ne": True}})
        if not invoice:
            raise HTTPException(404, "Rechnung nicht gefunden.")
        return invoice

    async def minimum_next_number(prefix):
        # Deleted records still reserve their number in the unique index.
        latest = await db.invoices.find_one(
            {"number": {"$gte": f"{prefix}00000001", "$lte": f"{prefix}{MAX_INVOICE_SEQUENCE:08d}"}},
            {"number": 1}, sort=[("number", DESCENDING)],
        )
        return int(latest["number"].rsplit("-", 1)[1]) + 1 if latest else 1

    async def configured_next_number(prefix):
        doc = await db.settings.find_one({"_id": f"invoice-numbering:{prefix}"}, {"next_number": 1})
        return doc["next_number"] if doc else 1

    async def numbering_status(year):
        prefix = production_number_prefix(year)
        minimum = await minimum_next_number(prefix)
        next_number = max(minimum, await configured_next_number(prefix))
        return {"year": year, "prefix": prefix, "minimum": minimum,
                "next_number": next_number if next_number <= MAX_INVOICE_SEQUENCE else None}

    async def invoice_fields(form, today, billing):
        issuer = issuer_from(await get_site_settings(), billing)
        due_date = form.due_date or today + timedelta(days=billing.due_days)
        if due_date < today or (form.paid_on and form.paid_on > today):
            raise HTTPException(422, "Fälligkeit darf nicht vor dem Rechnungsdatum und Zahlung nicht in der Zukunft liegen.")
        return {
            **form.model_dump(mode="json", exclude={"request_id", "items", "discount", "due_date", "paid_on"}),
            **invoice_amounts(form, billing.tax_mode), "issuer": issuer, "tax_mode": billing.tax_mode,
            "issued_on": today.isoformat(), "due_date": due_date.isoformat(),
        }

    async def pdf_response(invoice, filename, *, preview=False):
        pdf = await run_in_threadpool(build_invoice_pdf, invoice, preview=preview)
        return Response(pdf, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        })

    @router.get("/settings")
    async def settings():
        billing = await billing_settings()
        site = await get_site_settings()
        try:
            issuer_from(site, billing)
            setup_required = None
        except HTTPException as exc:
            setup_required = exc.detail
        return {"billing": billing, "site": site, "setup_required": setup_required, "today": berlin_today()}

    @router.put("/settings")
    async def update_settings(data: dict = Body(...)):
        billing = validated(BillingSettings, data)
        await db.settings.replace_one({"_id": "invoices"}, {"_id": "invoices", **billing.model_dump()}, upsert=True)
        return await settings()

    @router.get("/settings/numbering")
    async def read_numbering():
        return await numbering_status(berlin_today().year)

    @router.put("/settings/numbering")
    async def update_numbering(data: NumberingInput):
        year = berlin_today().year
        if data.year != year:
            raise HTTPException(409, "Das Rechnungsjahr hat gewechselt. Bitte Einstellungen neu laden.")
        prefix = production_number_prefix(year)
        minimum = await minimum_next_number(prefix)
        if minimum > MAX_INVOICE_SEQUENCE:
            raise HTTPException(409, "Der Rechnungsnummernkreis für dieses Jahr ist ausgeschöpft.")
        if data.next_number < minimum:
            raise HTTPException(409, f"Die nächste Nummer muss mindestens {prefix}{minimum:08d} sein.")
        await db.settings.update_one({"_id": f"invoice-numbering:{prefix}"},
                                     {"$set": {"next_number": data.next_number}}, upsert=True)
        return await numbering_status(year)

    @router.get("")
    async def list_invoices(
        before: str | None = None,
        archived: bool = False,
        year: Annotated[int | None, Query(ge=1900, le=9998)] = None,
    ):
        current_year = berlin_today().year
        if year and year > current_year:
            raise HTTPException(422, "Das Rechnungsjahr liegt in der Zukunft.")
        selected_year = year or current_year
        prefix = f"RE-CL-{selected_year:04d}-"
        if before and (not before.startswith(prefix) or not re.fullmatch(INVOICE_NUMBER_PATTERN, before)):
            raise HTTPException(422, "Ungültige Rechnungsnummer für das ausgewählte Jahr.")
        query = {
            "archived_at": {"$ne": None} if archived else None,
            "removed": {"$ne": True},
            "number": {"$gte": prefix, "$lt": before or f"RE-CL-{selected_year + 1:04d}-"},
        }
        docs = await db.invoices.find(query).sort("number", DESCENDING).limit(26).to_list(length=26)
        earliest = await db.invoices.find_one({}, {"number": 1}, sort=[("number", ASCENDING)])
        first_year = int(earliest["number"].split("-")[2]) if earliest else current_year
        return {
            "invoices": [summary(doc) for doc in docs[:25]],
            "next": docs[24]["number"] if len(docs) > 25 else None,
            "year": selected_year,
            "years": list(range(current_year, min(first_year, selected_year) - 1, -1)),
        }

    @router.post("/preview")
    async def preview_invoice(data: dict = Body(...)):
        form = validated(InvoiceInput, data)
        invoice = await invoice_fields(form, berlin_today(), await billing_settings())
        return await pdf_response(invoice, "Cleanora-Testrechnung.pdf", preview=True)

    @router.post("", status_code=201)
    async def issue(data: dict = Body(...), admin=Depends(get_admin)):
        form = validated(InvoiceInput, data)
        # Keep the fingerprint compatible with requests saved before time entry existed.
        excluded = {"request_id": True}
        if all(item.work_minutes is None for item in form.items):
            excluded["items"] = {"__all__": {"duration_minutes", "start_time", "end_time"}}
        payload = form.model_dump_json(exclude=excluded)
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        invoice_id = str(form.request_id)

        def replay(existing):
            if existing.get("removed"):
                raise HTTPException(410, "Diese Rechnung wurde dauerhaft gelöscht. Bitte eine neue Rechnung beginnen.")
            if existing["fingerprint"] != fingerprint:
                raise HTTPException(409, "Diese Rechnungsanfrage wurde bereits mit anderen Angaben gespeichert. Bitte die Rechnungsliste prüfen.")
            return summary(existing, details=True)

        existing = await db.invoices.find_one({"_id": invoice_id})
        if existing:
            return replay(existing)

        today = berlin_today()
        billing = await billing_settings()
        invoice = await invoice_fields(form, today, billing)
        bank = None
        if not form.paid_on:
            if form.payment_method == "bank":
                if not billing.iban:
                    raise HTTPException(422, "Bitte zuerst die Bankverbindung in den Rechnungseinstellungen hinterlegen.")
                bank = {"holder": billing.bank_holder, "iban": billing.iban, "bic": billing.bic}
            if form.payment_method == "link" and not form.payment_url:
                raise HTTPException(422, "Für eine offene Online-Zahlung ist ein Zahlungslink erforderlich.")
        now = datetime.now(timezone.utc)
        payment = {"method": form.payment_method, "paid_on": form.paid_on.isoformat(),
                   "recorded_by": admin["email"], "recorded_at": now.isoformat()} if form.paid_on else None
        invoice.update({
            "_id": invoice_id, "fingerprint": fingerprint, "bank": bank,
            "created_at": now, "created_by": admin["email"], "payment": payment,
        })
        prefix = production_number_prefix(today.year)
        # The unique index arbitrates concurrent inserts without reserving failed numbers.
        for _ in range(12):
            next_number = max(await minimum_next_number(prefix), await configured_next_number(prefix))
            if next_number > MAX_INVOICE_SEQUENCE:
                raise HTTPException(409, "Der Rechnungsnummernkreis für dieses Jahr ist ausgeschöpft.")
            invoice["number"] = f"{prefix}{next_number:08d}"
            try:
                await db.invoices.insert_one(invoice)
                return summary(invoice, details=True)
            except DuplicateKeyError:
                existing = await db.invoices.find_one({"_id": invoice_id})
                if existing:
                    return replay(existing)
        raise HTTPException(503, "Die Rechnungsnummer konnte derzeit nicht vergeben werden. Bitte erneut versuchen.")

    @router.get("/archive.zip")
    async def download_archive():
        archive = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
        cursor = db.invoices.find({"archived_at": {"$ne": None}, "removed": {"$ne": True}}).sort("number", DESCENDING)
        try:
            with ZipFile(archive, "w") as bundle:
                async for invoice in cursor:
                    pdf = await run_in_threadpool(build_invoice_pdf, invoice)
                    await run_in_threadpool(bundle.writestr, f'{invoice["number"]}.pdf', pdf)
                if not bundle.namelist():
                    raise HTTPException(404, "Das Rechnungsarchiv ist leer.")
            archive.seek(0)
        except BaseException:
            archive.close()
            raise

        def chunks():
            while chunk := archive.read(128 * 1024):
                yield chunk

        return StreamingResponse(chunks(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="Cleanora-Rechnungsarchiv.zip"',
            "Cache-Control": "private, no-store",
        }, background=BackgroundTask(archive.close))

    @router.get("/{invoice_id}")
    async def detail(invoice_id: UUID):
        return summary(await invoice_by_id(invoice_id), details=True)

    @router.delete("/{invoice_id}", status_code=204)
    async def delete_invoice(invoice_id: UUID, data: DeleteInput):
        invoice_id = str(invoice_id)
        invoice = await db.invoices.find_one({"_id": invoice_id}, {"number": 1})
        if not invoice:
            raise HTTPException(404, "Rechnung nicht gefunden.")
        if data.number != invoice["number"]:
            raise HTTPException(409, "Die bestätigte Rechnungsnummer stimmt nicht überein.")

        # Keep the number reserved in the same unique index. Replacing the document
        # atomically removes every invoice field without a window for number reuse.
        await db.invoices.replace_one(
            {"_id": invoice_id, "removed": {"$ne": True}},
            {"_id": invoice_id, "number": invoice["number"], "removed": True},
        )
        return Response(status_code=204)

    @router.put("/{invoice_id}/archive")
    async def set_archive(invoice_id: UUID, data: ArchiveInput, admin=Depends(get_admin)):
        query = {"_id": str(invoice_id), "removed": {"$ne": True},
                 "archived_at": None if data.archived else {"$ne": None}}
        if data.archived:
            change = {"$set": {"archived_at": datetime.now(timezone.utc).isoformat(),
                               "archived_by": admin["email"]}}
        else:
            change = {"$unset": {"archived_at": "", "archived_by": ""}}
        updated = await db.invoices.find_one_and_update(query, change, return_document=ReturnDocument.AFTER)
        return summary(updated if updated is not None else await invoice_by_id(invoice_id))

    @router.get("/{invoice_id}/pdf")
    async def download(invoice_id: UUID):
        invoice = await invoice_by_id(invoice_id)
        return await pdf_response(invoice, f'{invoice["number"]}.pdf')

    @router.post("/{invoice_id}/payment")
    async def record_payment(invoice_id: UUID, data: dict = Body(...), admin=Depends(get_admin)):
        form = validated(PaymentInput, data)
        if form.paid_on > berlin_today():
            raise HTTPException(422, "Das Zahlungsdatum darf nicht in der Zukunft liegen.")
        payment = {"method": form.method, "paid_on": form.paid_on.isoformat(), "recorded_by": admin["email"],
                   "recorded_at": datetime.now(timezone.utc).isoformat()}
        updated = await db.invoices.find_one_and_update(
            {"_id": str(invoice_id), "removed": {"$ne": True}, "payment": None}, {"$set": {"payment": payment}},
            return_document=ReturnDocument.AFTER,
        )
        if updated:
            return summary(updated)
        existing = await invoice_by_id(invoice_id)
        if (existing["payment"]["method"], existing["payment"]["paid_on"]) == (payment["method"], payment["paid_on"]):
            return summary(existing)
        raise HTTPException(409, "Für diese Rechnung wurde bereits eine Zahlung erfasst.")

    @router.post("/{invoice_id}/send")
    async def send(invoice_id: UUID, data: dict = Body(...)):
        form = validated(DeliveryInput, data)
        invoice = await invoice_by_id(invoice_id)
        recipient = form.to or invoice["customer_email"]
        if not recipient:
            raise HTTPException(422, "Bitte die E-Mail-Adresse des Empfängers eingeben.")
        cfg = await get_email_settings(with_password=True)
        if not all(cfg[key] for key in ("smtp_host", "smtp_user", "smtp_password")):
            raise HTTPException(503, "Bitte zuerst den SMTP-Versand unter E-Mail-Einstellungen einrichten.")

        billing = await billing_settings()
        number = invoice["number"]
        pdf = await run_in_threadpool(build_invoice_pdf, invoice)
        msg = await run_in_threadpool(
            build_invoice_email, invoice, recipient, cfg["smtp_from"] or cfg["smtp_user"], pdf,
            sender_name=billing.email_sender_name, subject_template=billing.email_subject,
        )
        try:
            await send_smtp_message(msg, cfg)
        except Exception as exc:
            logger.warning("SMTP-Rechnungsversand fehlgeschlagen: %s (%s)", number, type(exc).__name__)
            raise HTTPException(502, "Die Rechnung konnte per E-Mail nicht gesendet werden.") from None
        delivery = {"sent_to": recipient, "sent_at": datetime.now(timezone.utc).isoformat()}
        await db.invoices.update_one({"_id": str(invoice_id), "removed": {"$ne": True}}, {"$set": delivery})
        return delivery

    return router
