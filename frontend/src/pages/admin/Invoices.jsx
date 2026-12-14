import { useEffect, useRef, useState } from "react";
import { Archive, ArchiveRestore, ArrowLeft, Check, Download, FileText, Mail, Plus, Settings, Trash2 } from "lucide-react";
import { toast } from "sonner";
import api from "@/lib/api";

const endpoint = "/admin/invoices";
const inputClass = "w-full rounded-md border border-white/20 bg-white/5 px-3 py-2.5 text-sm text-white outline-none focus:border-aqua [color-scheme:dark]";
const primary = "inline-flex items-center justify-center gap-2 rounded-md bg-aqua px-4 py-2.5 text-sm font-semibold text-precision hover:bg-teal-300 disabled:opacity-50";
const secondary = "inline-flex items-center justify-center gap-2 rounded-md border border-white/20 px-4 py-2.5 text-sm font-medium hover:border-white/60 disabled:opacity-50";
const sectionClass = "space-y-4 rounded-lg border border-white/15 bg-white/[0.03] p-4 sm:p-6";
const methods = { cash: "Barzahlung", bank: "SEPA-Überweisung", link: "Online-Zahlungslink" };
const units = ["Std.", "Pauschale", "Stk.", "m²", "Einsatz"];
const currency = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
const amount = (cents) => currency.format(cents / 100);
const dateLabel = (iso) => iso?.split("-").reverse().join(".");
const newItem = () => ({
  key: crypto.randomUUID(), description: "", quantity: "1", unit: "Std.", unit_price: "",
  timeMode: "duration", duration: "", startTime: "", endTime: "",
});
const numericHundredths = (number) => Math.round(Number(number || 0) * 100);
const durationPattern = "[0-9]{1,5}(:[0-5][0-9])?";
const timeDuration = new RegExp(`^${durationPattern}$`);

function toMinutes(value) {
  const [hours, minutes = 0] = value.split(":").map(Number);
  return hours * 60 + minutes;
}

function workingMinutes(item) {
  if (item.timeMode === "range") {
    if (!item.startTime || !item.endTime) return 0;
    return (toMinutes(item.endTime) - toMinutes(item.startTime) + 1440) % 1440;
  }
  return timeDuration.test(item.duration) ? toMinutes(item.duration) : 0;
}

function durationLabel(minutes) {
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")} Std.`;
}

function itemTotal(item) {
  const price = numericHundredths(item.unit_price);
  return item.unit === "Std."
    ? Math.floor((workingMinutes(item) * price + 30) / 60)
    : Math.round(numericHundredths(item.quantity) * price / 100);
}

function workingTimeSummary(item) {
  const minutes = workingMinutes(item);
  if (minutes > 0) return `${durationLabel(minutes)} · ${amount(itemTotal(item))}`;
  if (item.timeMode === "range" && item.startTime && item.startTime === item.endTime) {
    return "Beginn und Ende müssen unterschiedlich sein.";
  }
  return "Arbeitszeit eingeben";
}

function invoiceItemPayload(item) {
  const details = { description: item.description, unit: item.unit, unit_price: item.unit_price };
  if (item.unit !== "Std.") return { ...details, quantity: item.quantity };
  return item.timeMode === "range"
    ? { ...details, start_time: item.startTime, end_time: item.endTime }
    : { ...details, duration_minutes: workingMinutes(item) };
}

function addDays(date, days) {
  const utc = new Date(`${date}T00:00:00Z`);
  utc.setUTCDate(utc.getUTCDate() + Number(days));
  return utc.toISOString().slice(0, 10);
}

function asDraft(settings) {
  const { today, billing } = settings;
  return {
    request_id: crypto.randomUUID(), customer_name: "", customer_company: "", customer_street: "",
    customer_city: "", customer_country: "Deutschland", customer_email: "", service_from: today,
    service_to: "", service_address: "", items: [newItem()], discount: "", notes: "",
    payment_method: "bank", payment_url: "", paid: false, paid_on: today, due_date: addDays(today, billing.due_days),
  };
}

function errorMessage(error) {
  if (typeof error?.response?.data?.detail === "string") return error.response.data.detail;
  return "Der Vorgang ist fehlgeschlagen. Bitte erneut versuchen.";
}

function saveDownload(data, filename) {
  const url = URL.createObjectURL(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function actionError(error) {
  if (error?.response?.data instanceof Blob) {
    try {
      const detail = JSON.parse(await error.response.data.text()).detail;
      if (typeof detail === "string") return detail;
    } catch {
      // A proxy can return a non-JSON error for a PDF download.
    }
  }
  return errorMessage(error);
}

function Field({ label, wide = false, ...props }) {
  return (
    <label className={`block space-y-1.5 text-sm text-white/85 ${wide ? "sm:col-span-2" : ""}`}>
      <span>{label}</span>
      <input className={inputClass} {...props} />
    </label>
  );
}

function SelectField({ label, children, ...props }) {
  return (
    <label className="block space-y-1.5 text-sm text-white/85">
      <span>{label}</span>
      <select className={inputClass} {...props}>{children}</select>
    </label>
  );
}

function BillingSettings({ settings, onSaved, onBack }) {
  const [values, setValues] = useState(settings.billing);
  const [saving, setSaving] = useState(false);
  const set = (key) => (event) => setValues((current) => ({ ...current, [key]: event.target.value }));
  const site = settings.site;
  async function save(event) {
    event.preventDefault();
    setSaving(true);
    try {
      const { data } = await api.put(`${endpoint}/settings`, values);
      onSaved(data);
      toast.success("Rechnungseinstellungen gespeichert.");
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }
  return (
    <form className="space-y-4" onSubmit={save}>
      <div className={sectionClass}>
        <h3 className="text-lg font-semibold">Rechnungsaussteller</h3>
        <p className="text-sm text-white/65">
          Die Angaben unter „Firmendaten“ werden bei der Ausstellung übernommen.
        </p>
        <p className="text-sm leading-6">
          {site.legal_name}<br />
          {site.owner_name || "Inhaber fehlt"}<br />
          {site.street}, {site.city}<br />
          {site.public_email}
          {site.ust_id && <><br />USt-IdNr. {site.ust_id}</>}
        </p>
        {settings.setup_required && <p className="text-sm text-amber-200">{settings.setup_required}</p>}
      </div>
      <div className={sectionClass}>
        <h3 className="text-lg font-semibold">Steuer und Bankverbindung</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label="Besteuerung" value={values.tax_mode ?? ""} onChange={(e) => setValues({ ...values, tax_mode: e.target.value || null })} required>
            <option value="">Bitte auswählen</option>
            <option value="small_business">Kleinunternehmer gemäß § 19 UStG</option>
            <option value="standard">Regelbesteuerung · 19 % Umsatzsteuer</option>
          </SelectField>
          <Field label="Steuernummer (wenn keine USt-IdNr. hinterlegt ist)" value={values.tax_number} onChange={set("tax_number")} maxLength={40} />
          <Field label="Kontoinhaber" value={values.bank_holder} onChange={set("bank_holder")} maxLength={70} autoComplete="off" />
          <Field label="IBAN" value={values.iban} onChange={set("iban")} maxLength={42} autoComplete="off" />
          <Field label="BIC" value={values.bic} onChange={set("bic")} maxLength={11} autoComplete="off" />
          <Field label="Standard-Zahlungsfrist in Tagen" value={values.due_days} onChange={set("due_days")} type="number" min="0" max="365" required />
        </div>
        <p className="text-sm text-white/65">Bei offenen SEPA-Rechnungen enthält das PDF die Bankverbindung und einen Banking-QR-Code.</p>
      </div>
      <div className={sectionClass}>
        <h3 className="text-lg font-semibold">Rechnungs-E-Mail</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Absendername" value={values.email_sender_name} onChange={set("email_sender_name")}
            maxLength={100} placeholder={site.legal_name} />
          <Field label="E-Mail-Betreff" value={values.email_subject} onChange={set("email_subject")}
            maxLength={160} placeholder="Ihre neue Rechnung {rechnungsnummer}" />
        </div>
        <p className="text-sm text-white/65">
          Der Absendername ersetzt den angezeigten Namen. Die Absenderadresse kommt aus den E-Mail-Einstellungen.
        </p>
        <p className="text-sm text-white/65">
          Im Betreff kannst du optional <code>{"{rechnungsnummer}"}</code>, <code>{"{firma}"}</code>,{" "}
          <code>{"{kunde}"}</code> oder <code>{"{betrag}"}</code> verwenden.
        </p>
      </div>
      <div className="flex flex-wrap gap-3">
        <button type="submit" className={primary} disabled={saving}>{saving ? "Wird gespeichert…" : "Einstellungen speichern"}</button>
        <button type="button" className={secondary} onClick={onBack} disabled={saving}>Zur Übersicht</button>
      </div>
    </form>
  );
}

function InvoiceNumberingSettings() {
  const [numbering, setNumbering] = useState(null);
  const [nextNumber, setNextNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const path = `${endpoint}/settings/numbering`;

  function apply(data) {
    setNumbering(data);
    setNextNumber(data.next_number === null ? "" : String(data.next_number));
  }

  async function load(signal) {
    setLoadError("");
    try {
      const { data } = await api.get(path, { signal });
      apply(data);
    } catch (error) {
      if (!signal?.aborted) setLoadError(errorMessage(error));
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, []);

  async function save(event) {
    event.preventDefault();
    setBusy(true);
    try {
      const { data } = await api.put(path, { year: numbering.year, next_number: Number(nextNumber) });
      apply(data);
      toast.success("Nächste Rechnungsnummer gespeichert.");
    } catch (error) {
      toast.error(errorMessage(error));
      if (error?.response?.status === 409) await load();
    } finally {
      setBusy(false);
    }
  }

  const validNumber = numbering && nextNumber !== "" && Number.isInteger(Number(nextNumber))
    && Number(nextNumber) >= numbering.minimum && Number(nextNumber) <= 99999999;

  return (
    <form className={sectionClass} onSubmit={save}>
      <h3 className="text-lg font-semibold">Rechnungsnummern</h3>
      {loadError ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-amber-200">{loadError}</p>
          <button type="button" className={secondary} onClick={() => load()}>Erneut laden</button>
        </div>
      ) : !numbering ? (
        <p role="status" className="text-sm text-white/65">Rechnungsnummern werden geladen…</p>
      ) : numbering.next_number === null ? (
        <p className="text-sm text-amber-200">Der Nummernkreis für {numbering.year} ist ausgeschöpft.</p>
      ) : (
        <>
          <p className="text-sm text-white/65">
            Diese Einstellung gilt für {numbering.year}. Nach jeder ausgestellten Rechnung zählt Cleanora automatisch weiter.
            Im neuen Jahr beginnt eine neue Jahresfolge bei 1.
          </p>
          <div className="grid items-end gap-3 sm:grid-cols-[minmax(0,14rem)_1fr]">
            <Field label="Nächste laufende Nummer" type="number" min={numbering.minimum} max="99999999" step="1"
              value={nextNumber} onChange={(event) => setNextNumber(event.target.value)} required disabled={busy} />
            <p className="pb-2 text-sm text-white/75" aria-live="polite">
              {validNumber ? <strong>{numbering.prefix}{String(Number(nextNumber)).padStart(8, "0")}</strong> : (
                <>Kleinste verfügbare Nummer: {numbering.minimum}</>
              )}
            </p>
          </div>
          <button type="submit" className={primary} disabled={busy || !validNumber}>
            {busy ? "Wird gespeichert…" : "Nächste Nummer speichern"}
          </button>
        </>
      )}
    </form>
  );
}

function InvoiceForm({ settings, onIssued, onSettings }) {
  const [form, setForm] = useState(() => asDraft(settings));
  const [saving, setSaving] = useState("");
  const set = (key) => (event) => {
    const value = event.target.type === "checkbox" ? event.target.checked : event.target.value;
    setForm((current) => ({ ...current, [key]: value }));
  };
  const setItem = (key, field) => (event) => {
    const { value } = event.target;
    setForm((current) => ({
      ...current,
      items: current.items.map((item) => item.key === key ? { ...item, [field]: value } : item),
    }));
  };
  const invalidTime = form.items.some((item) => item.unit === "Std."
    && (workingMinutes(item) < 1 || workingMinutes(item) > 600000));
  const subtotal = form.items.reduce((sum, item) => sum + itemTotal(item), 0);
  const net = subtotal - numericHundredths(form.discount);
  const taxable = settings.billing.tax_mode === "standard";
  const vat = taxable ? Math.round(net * 19 / 100) : 0;
  const needsBank = !form.paid && form.payment_method === "bank" && !settings.billing.iban;

  async function issue(event) {
    event.preventDefault();
    const testPdf = event.nativeEvent.submitter?.value === "preview";
    setSaving(testPdf ? "preview" : "issue");
    const { paid, ...draft } = form;
    try {
      const payload = {
        ...draft,
        customer_email: draft.customer_email || null,
        service_to: draft.service_to || null,
        due_date: !paid && draft.due_date ? draft.due_date : null,
        paid_on: paid ? draft.paid_on : null,
        payment_url: !testPdf && !paid && draft.payment_method === "link" ? draft.payment_url || null : null,
        discount: draft.discount || "0",
        items: draft.items.map(invoiceItemPayload),
      };
      if (testPdf) {
        const { data } = await api.post(`${endpoint}/preview`, payload, { responseType: "blob" });
        saveDownload(data, "Cleanora-Testrechnung.pdf");
        return;
      }
      const { data } = await api.post(endpoint, payload);
      toast.success(`Rechnung ${data.number} ausgestellt.`);
      onIssued(data);
    } catch (error) {
      toast.error(await actionError(error));
    } finally {
      setSaving("");
    }
  }
  return (
    <form className="space-y-4" onSubmit={issue}>
      <fieldset disabled={Boolean(saving)} className={sectionClass}>
        <h3 className="text-lg font-semibold">Rechnungsempfänger</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Vor- und Nachname / Firmenname" value={form.customer_name} onChange={set("customer_name")} required maxLength={120} />
          <Field label="Firma (optional)" value={form.customer_company} onChange={set("customer_company")} maxLength={120} />
          <Field label="Straße und Hausnummer" value={form.customer_street} onChange={set("customer_street")} required maxLength={120} />
          <Field label="Postleitzahl und Ort" value={form.customer_city} onChange={set("customer_city")} required maxLength={120} />
          <Field label="Land" value={form.customer_country} onChange={set("customer_country")} required maxLength={120} />
          <Field label="E-Mail für den Versand (optional)" type="email" value={form.customer_email} onChange={set("customer_email")} maxLength={254} />
        </div>
      </fieldset>
      <fieldset disabled={Boolean(saving)} className={sectionClass}>
        <h3 className="text-lg font-semibold">Reinigungsleistung</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Leistungsdatum / Zeitraum von" type="date" value={form.service_from} onChange={set("service_from")} required />
          <Field label="Zeitraum bis (optional)" type="date" value={form.service_to} onChange={set("service_to")} min={form.service_from || undefined} />
          <Field label="Adresse des Objekts (optional)" value={form.service_address} onChange={set("service_address")} maxLength={200} wide />
        </div>
        <div className="divide-y divide-white/10">
          {form.items.map((item, index) => (
            <div key={item.key} className="grid grid-cols-2 items-end gap-3 py-4 sm:grid-cols-[minmax(0,2fr)_6rem_7rem_8rem_2.5rem]">
              <label className="col-span-2 block space-y-1.5 text-sm text-white/85 sm:col-span-1">
                <span>Leistung {index + 1}</span>
                <textarea className={inputClass} rows={1} value={item.description} onChange={setItem(item.key, "description")} required maxLength={300} placeholder="z. B. Unterhaltsreinigung" />
              </label>
              {item.unit === "Std." ? (
                <SelectField label="Zeitangabe" value={item.timeMode} onChange={setItem(item.key, "timeMode")}>
                  <option value="duration">Arbeitsdauer</option>
                  <option value="range">Von–bis</option>
                </SelectField>
              ) : (
                <Field label="Menge" type="number" min="0.01" max="10000" step="0.01" value={item.quantity} onChange={setItem(item.key, "quantity")} required />
              )}
              <SelectField label="Einheit" value={item.unit} onChange={setItem(item.key, "unit")}>
                {units.map((unit) => <option key={unit}>{unit}</option>)}
              </SelectField>
              <Field label={item.unit === "Std." ? (taxable ? "Stundensatz netto (€)" : "Stundensatz (€)") : (taxable ? "Netto je Einheit (€)" : "Preis je Einheit (€)")}
                type="number" min="0" max="9999999" step="0.01" value={item.unit_price} onChange={setItem(item.key, "unit_price")} required />
              <button type="button" className={`${secondary} px-2`} aria-label={`Position ${index + 1} entfernen`} disabled={form.items.length === 1}
                onClick={() => setForm((current) => ({ ...current, items: current.items.filter((row) => row.key !== item.key) }))}>
                <Trash2 size={16} />
              </button>
              {item.unit === "Std." && (
                <div className="col-span-full grid items-end gap-3 rounded-md bg-white/5 p-3 sm:grid-cols-3">
                  {item.timeMode === "range" ? (
                    <>
                      <Field label="Von" type="time" value={item.startTime} onChange={setItem(item.key, "startTime")} required />
                      <Field label="Bis" type="time" value={item.endTime} onChange={setItem(item.key, "endTime")} required />
                    </>
                  ) : (
                    <Field label="Dauer (Std:Min)" type="text" pattern={durationPattern} placeholder="z. B. 4 oder 4:36"
                      value={item.duration} onChange={setItem(item.key, "duration")} maxLength={8} required />
                  )}
                  <p className="self-center text-sm text-white/75" aria-live="polite">
                    {workingTimeSummary(item)}
                    {item.timeMode === "range" && item.endTime && item.endTime < item.startTime && (
                      <span className="block text-white/60">Ende am Folgetag</span>
                    )}
                  </p>
                </div>
              )}
            </div>
          ))}
        </div>
        <button type="button" className={secondary} disabled={form.items.length >= 50}
          onClick={() => setForm((current) => ({ ...current, items: [...current.items, newItem()] }))}>
          <Plus size={16} /> Position hinzufügen
        </button>
        <div className="flex flex-wrap items-end justify-between gap-5 border-t border-white/15 pt-4">
          <Field label="Rabatt in Euro (optional)" type="number" min="0" max="9999999" step="0.01" value={form.discount} onChange={set("discount")} />
          <div className="text-right">
            {taxable && <p className="text-sm text-white/65">Netto {amount(net)} · Umsatzsteuer {amount(vat)}</p>}
            <p className="font-semibold">Rechnungsbetrag {amount(net + vat)}</p>
          </div>
        </div>
      </fieldset>
      <fieldset disabled={Boolean(saving)} className={sectionClass}>
        <h3 className="text-lg font-semibold">Zahlung</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label="Zahlungsart" value={form.payment_method} onChange={set("payment_method")}>
            {Object.entries(methods).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </SelectField>
          {form.paid
            ? <Field label="Bezahlt am" type="date" value={form.paid_on} onChange={set("paid_on")} max={settings.today} required />
            : <Field label="Fällig am" type="date" value={form.due_date} onChange={set("due_date")} min={settings.today} required />}
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input type="checkbox" className="accent-aqua" checked={form.paid} onChange={set("paid")} />
            Zahlung bereits erhalten
          </label>
          {!form.paid && form.payment_method === "link" && (
            <>
              <Field label="HTTPS-Zahlungslink" type="url" value={form.payment_url} onChange={set("payment_url")} maxLength={512} placeholder="https://…" wide />
              <p className="text-sm text-white/65 sm:col-span-2">Zahlungslink für den Rechnungsbetrag beim Anbieter erstellen und hier einfügen. Den Zahlungseingang später im Admin-Bereich erfassen.</p>
            </>
          )}
          {needsBank && (
            <p className="text-sm text-amber-200 sm:col-span-2">
              Für eine SEPA-Rechnung die <button type="button" className="underline" onClick={onSettings}>Bankverbindung in den Einstellungen</button> hinterlegen.
            </p>
          )}
          <label className="block space-y-1.5 text-sm text-white/85 sm:col-span-2">
            <span>Hinweis auf der Rechnung (optional)</span>
            <textarea className={inputClass} rows={2} value={form.notes} onChange={set("notes")} maxLength={600} />
          </label>
        </div>
      </fieldset>
      {settings.setup_required && (
        <p className="text-sm text-amber-200">{settings.setup_required}{" "}
          <button type="button" className="underline" onClick={onSettings}>Rechnungseinstellungen öffnen</button>
        </p>
      )}
      <p className="text-sm text-white/65">Für einen Probelauf das Test-PDF verwenden. Die fortlaufende Nummer wird erst bei der verbindlichen Ausstellung vergeben.</p>
      <div className="flex flex-wrap gap-3">
        <button type="submit" name="action" value="issue" className={primary}
          disabled={Boolean(saving) || needsBank || Boolean(settings.setup_required) || invalidTime || net <= 0}>
          <FileText size={17} /> {saving === "issue" ? "Wird ausgestellt…" : "Rechnung verbindlich ausstellen"}
        </button>
        <button type="submit" name="action" value="preview" className={secondary}
          disabled={Boolean(saving) || Boolean(settings.setup_required) || invalidTime || net <= 0}>
          <Download size={17} /> {saving === "preview" ? "Test-PDF wird erstellt…" : "Test-PDF ohne Rechnungsnummer"}
        </button>
      </div>
    </form>
  );
}

function PaymentStatus({ invoice, today }) {
  if (invoice.payment) return <span className="font-medium text-teal-200">Bezahlt</span>;
  if (invoice.due_date < today) return <span className="font-medium text-amber-200">Überfällig</span>;
  return <span className="text-white/75">Offen</span>;
}

function InvoiceDetail({ invoice, today, onUpdated, onDeleted }) {
  const [busy, setBusy] = useState("");
  const [email, setEmail] = useState(invoice.customer_email || "");
  const [method, setMethod] = useState(invoice.payment_method);
  const [date, setDate] = useState(today);
  const [recording, setRecording] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [retentionConfirmed, setRetentionConfirmed] = useState(false);
  const [details, setDetails] = useState(invoice.items ? invoice : null);
  const [detailsError, setDetailsError] = useState("");
  const path = `${endpoint}/${invoice.id}`;

  useEffect(() => {
    const controller = new AbortController();
    api.get(path, { signal: controller.signal }).then(({ data }) => {
      setDetails(data);
    }).catch((error) => {
      if (!controller.signal.aborted) setDetailsError(errorMessage(error));
    });
    return () => controller.abort();
  }, [path]);

  async function action(kind, run) {
    setBusy(kind);
    try {
      await run();
    } catch (error) {
      toast.error(await actionError(error));
    } finally {
      setBusy("");
    }
  }

  function saveArchive(archived) {
    action("archive", async () => {
      const { data } = await api.put(`${path}/archive`, { archived });
      onUpdated(data);
      setConfirmArchive(false);
      toast.success(archived ? "Rechnung archiviert." : "Rechnung wiederhergestellt.");
    });
  }

  return (
    <div className="space-y-4">
      <div className={sectionClass}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h3 className="text-xl font-semibold">{invoice.number}</h3>
            <p className="mt-1 text-sm text-white/70">{invoice.customer_company && `${invoice.customer_company} · `}{invoice.customer_name}</p>
            {invoice.archived_at && <p className="mt-1 text-sm text-white/70">Archiviert am {new Date(invoice.archived_at).toLocaleDateString("de-DE", { timeZone: "Europe/Berlin" })}</p>}
          </div>
          <div className="text-right">
            <p className="text-xl font-semibold">{amount(invoice.total)}</p>
            <PaymentStatus invoice={invoice} today={today} />
          </div>
        </div>
        <dl className="grid gap-3 text-sm sm:grid-cols-3">
          <div><dt className="text-white/60">Rechnungsdatum</dt><dd>{dateLabel(invoice.issued_on)}</dd></div>
          <div><dt className="text-white/60">{invoice.payment ? "Bezahlt am" : "Fälligkeit"}</dt><dd>{dateLabel(invoice.payment?.paid_on || invoice.due_date)}</dd></div>
          <div><dt className="text-white/60">Zahlungsart</dt><dd>{methods[invoice.payment?.method || invoice.payment_method]}</dd></div>
        </dl>
        <div className="flex flex-wrap gap-3">
          <button type="button" className={primary} disabled={Boolean(busy)} onClick={() => action("pdf", async () => {
            const { data } = await api.get(`${path}/pdf`, { responseType: "blob" });
            saveDownload(data, `${invoice.number}.pdf`);
          })}><Download size={16} /> {busy === "pdf" ? "PDF wird geladen…" : "PDF herunterladen"}</button>
          {!invoice.payment && <button type="button" className={secondary} disabled={Boolean(busy)} onClick={() => setRecording(!recording)}>
            <Check size={16} /> Zahlung erfassen
          </button>}
          {invoice.archived_at ? (
            <button type="button" className={secondary} disabled={Boolean(busy) || confirmDelete} onClick={() => saveArchive(false)}>
              <ArchiveRestore size={16} /> Wiederherstellen
            </button>
          ) : (
            <button type="button" className={secondary} disabled={Boolean(busy) || confirmArchive || confirmDelete}
              aria-expanded={confirmArchive} onClick={() => setConfirmArchive(true)}>
              <Archive size={16} /> Rechnung archivieren
            </button>
          )}
          <button type="button" className={`${secondary} text-red-200`} disabled={Boolean(busy) || confirmDelete || confirmArchive}
            aria-expanded={confirmDelete} onClick={() => setConfirmDelete(true)}>
            <Trash2 size={16} /> Dauerhaft löschen
          </button>
        </div>
        {confirmDelete && (
          <form className="space-y-3 rounded-md border border-red-400/40 p-4" onSubmit={(event) => {
            event.preventDefault();
            if (!retentionConfirmed || busy) return;
            action("delete", async () => {
              await api.delete(path, { data: { number: invoice.number, retention_confirmed: true } });
              toast.success("Rechnung dauerhaft gelöscht.");
              onDeleted(invoice.id);
            });
          }}>
            <p className="text-sm text-white/85">
              Rechnung {invoice.number} wird mit allen Rechnungsdaten aus Cleanora entfernt.
              Die Nummer bleibt vergeben. Bei einem bereits versendeten Beleg bleibt die Kopie beim Empfänger.
            </p>
            <label className="flex items-start gap-2 text-sm text-white/85">
              <input type="checkbox" className="mt-1 accent-aqua" checked={retentionConfirmed} required
                disabled={Boolean(busy)} onChange={(event) => setRetentionConfirmed(event.target.checked)} />
              Soweit eine Aufbewahrungspflicht besteht, habe ich eine Kopie außerhalb von Cleanora gesichert.
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="submit" className="rounded-md bg-red-200 px-4 py-2.5 text-sm font-semibold text-precision hover:bg-red-100 disabled:opacity-50"
                disabled={!retentionConfirmed || Boolean(busy)}>
                {busy === "delete" ? "Wird gelöscht…" : "Löschen bestätigen"}
              </button>
              <button type="button" className={secondary} disabled={Boolean(busy)} onClick={() => {
                setRetentionConfirmed(false);
                setConfirmDelete(false);
              }}>Abbrechen</button>
            </div>
          </form>
        )}
        {confirmArchive && (
          <div className="space-y-3 rounded-md border border-white/15 p-4">
            <p className="text-sm text-white/85">Rechnung aus der aktiven Übersicht entfernen? PDF und Zahlungsstatus bleiben im Archiv verfügbar.</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={primary} disabled={Boolean(busy)} onClick={() => saveArchive(true)}>Archivieren bestätigen</button>
              <button type="button" className={secondary} disabled={Boolean(busy)} onClick={() => setConfirmArchive(false)}>Abbrechen</button>
            </div>
          </div>
        )}
        {recording && !invoice.payment && (
          <form className="grid items-end gap-3 border-t border-white/15 pt-4 sm:grid-cols-[1fr_1fr_auto]" onSubmit={(event) => {
            event.preventDefault();
            action("payment", async () => {
              const { data } = await api.post(`${path}/payment`, { method, paid_on: date });
              onUpdated(data);
              setRecording(false);
              toast.success("Zahlung erfasst.");
            });
          }}>
            <SelectField label="Erhalten per" value={method} onChange={(event) => setMethod(event.target.value)}>
              {Object.entries(methods).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </SelectField>
            <Field label="Zahlungsdatum" type="date" value={date} onChange={(event) => setDate(event.target.value)} max={today} required />
            <button type="submit" className={primary} disabled={Boolean(busy)}>Zahlung bestätigen</button>
          </form>
        )}
      </div>
      {detailsError && <p role="alert" className="text-sm text-amber-200">{detailsError}</p>}
      {details && (
        <div className={sectionClass}>
          <div className="grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <h3 className="text-white/60">Rechnungsanschrift</h3>
              <p>{details.customer_street}<br />{details.customer_city}<br />{details.customer_country}</p>
            </div>
            <div>
              <h3 className="text-white/60">Leistungszeitraum</h3>
              <p>{dateLabel(details.service_from)}{details.service_to && details.service_to !== details.service_from && ` – ${dateLabel(details.service_to)}`}</p>
              {details.service_address && <p>{details.service_address}</p>}
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-white/15 text-white/65">
                <tr>
                  <th scope="col" className="py-2 pr-3 font-medium">Leistung</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Menge</th>
                  <th scope="col" className="py-2 text-right font-medium">{details.tax_mode === "standard" ? "Netto" : "Betrag"}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/10">
                {details.items.map((item, index) => (
                  <tr key={index}>
                    <td className="whitespace-pre-line break-words py-2 pr-3">
                      {item.description}
                      {item.start_time && <span className="block text-white/60">{item.start_time}–{item.end_time} Uhr
                        {item.end_time < item.start_time && " (Folgetag)"}</span>}
                    </td>
                    <td className="whitespace-nowrap py-2 pr-3">
                      {item.duration_minutes ? durationLabel(item.duration_minutes) : `${item.quantity.replace(".", ",")} ${item.unit}`}
                    </td>
                    <td className="whitespace-nowrap py-2 text-right">{amount(item.total)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {details.notes && <p className="whitespace-pre-line text-sm text-white/70">{details.notes}</p>}
        </div>
      )}
      <form className={sectionClass} onSubmit={(event) => {
        event.preventDefault();
        action("send", async () => {
          const { data } = await api.post(`${path}/send`, { to: email });
          onUpdated(data);
          toast.success("Rechnung wurde per E-Mail gesendet.");
        });
      }}>
        <h3 className="text-lg font-semibold">Rechnung per E-Mail senden</h3>
        <div className="grid items-end gap-3 sm:grid-cols-[1fr_auto]">
          <Field label="E-Mail-Adresse des Empfängers" type="email" value={email} onChange={(event) => setEmail(event.target.value)} required maxLength={254} />
          <button type="submit" className={secondary} disabled={Boolean(busy)}><Mail size={16} /> {busy === "send" ? "Wird gesendet…" : "PDF senden"}</button>
        </div>
        {invoice.sent_at && <p className="text-sm text-white/60">Zuletzt gesendet am {new Date(invoice.sent_at).toLocaleString("de-DE", { timeZone: "Europe/Berlin" })} an {invoice.sent_to}.</p>}
      </form>
    </div>
  );
}

export default function Invoices() {
  const [settings, setSettings] = useState(null);
  const [view, setView] = useState("list");
  const [invoices, setInvoices] = useState([]);
  const [archived, setArchived] = useState(false);
  const [year, setYear] = useState(null);
  const [years, setYears] = useState([]);
  const [next, setNext] = useState(null);
  const [selected, setSelected] = useState(null);
  const [draftVersion, setDraftVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [downloading, setDownloading] = useState(null);
  const listRequest = useRef(0);

  async function load(before, archiveView = archived, invoiceYear = year) {
    const request = ++listRequest.current;
    setLoading(true);
    setLoadError("");
    try {
      const [billing, page] = await Promise.all([
        before ? null : api.get(`${endpoint}/settings`),
        api.get(endpoint, { params: { before, archived: archiveView, year: invoiceYear } }),
      ]);
      if (request !== listRequest.current) return;
      if (billing) setSettings(billing.data);
      setInvoices((previous) => before ? [...previous, ...page.data.invoices] : page.data.invoices);
      setNext(page.data.next);
      setYear(page.data.year);
      setYears(page.data.years);
    } catch (error) {
      if (request === listRequest.current) setLoadError(errorMessage(error));
    } finally {
      if (request === listRequest.current) setLoading(false);
    }
  }

  useEffect(() => { load(); }, []);

  function updateSelected(fields) {
    setSelected((invoice) => ({ ...invoice, ...fields }));
    if (fields.id && Boolean(fields.archived_at) !== archived) {
      setInvoices((previous) => previous.filter((invoice) => invoice.id !== fields.id));
      load();
      return;
    }
    setInvoices((previous) => previous.map((invoice) => invoice.id === selected.id ? { ...invoice, ...fields } : invoice));
  }

  function removeInvoice(id) {
    setInvoices((previous) => previous.filter((invoice) => invoice.id !== id));
    setView("list");
    load();
  }

  async function downloadArchived(invoice) {
    setDownloading(invoice?.id || "all");
    try {
      const file = invoice ? `${invoice.number}.pdf` : "Cleanora-Rechnungsarchiv.zip";
      const route = invoice ? `${endpoint}/${invoice.id}/pdf` : `${endpoint}/archive.zip`;
      const { data } = await api.get(route, { responseType: "blob" });
      saveDownload(data, file);
    } catch (error) {
      toast.error(await actionError(error));
    } finally {
      setDownloading(null);
    }
  }

  function switchArchive() {
    setArchived(!archived);
    setInvoices([]);
    setNext(null);
    load(undefined, !archived);
  }

  function switchYear(event) {
    const picked = Number(event.target.value);
    setYear(picked);
    setInvoices([]);
    setNext(null);
    load(undefined, archived, picked);
  }

  function showInvoice(invoice) {
    setSelected(invoice);
    setView("detail");
  }

  if (!settings) {
    return loadError ? <div className={sectionClass}>
      <p role="alert">{loadError}</p><button className={secondary} type="button" onClick={() => load()}>Erneut laden</button>
    </div> : <p role="status" className="text-sm text-white/60">Rechnungen werden geladen…</p>;
  }

  return (
    <section className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-display text-2xl font-semibold">
          {{ list: archived ? "Rechnungsarchiv" : "Rechnungen", create: "Neue Rechnung", settings: "Rechnungseinstellungen", detail: "Rechnung" }[view]}
        </h2>
        <div className="flex flex-wrap gap-2">
          {view !== "list" && <button type="button" className={secondary} onClick={() => setView("list")}><ArrowLeft size={16} /> Übersicht</button>}
          {view === "list" && (
            <button type="button" className={secondary} onClick={switchArchive} disabled={loading}>
              <Archive size={16} /> {archived ? "Aktive Rechnungen" : "Archiv"}
            </button>
          )}
          {view === "list" && archived && (
            <button type="button" className={primary} onClick={() => downloadArchived()} disabled={Boolean(downloading)}>
              <Download size={16} /> {downloading === "all" ? "Archiv wird erstellt…" : "Alle als ZIP herunterladen"}
            </button>
          )}
          {view === "list" && !archived && <button type="button" className={secondary} onClick={() => setView("settings")}><Settings size={16} /> Einstellungen</button>}
          {view === "list" && !archived && <button type="button" className={primary} onClick={() => setView("create")}><Plus size={16} /> Neue Rechnung</button>}
        </div>
      </header>
      {view === "settings" && (
        <>
          <InvoiceNumberingSettings />
          <BillingSettings settings={settings} onSaved={setSettings} onBack={() => setView("list")} />
        </>
      )}
      <div hidden={view !== "create"}>
        <InvoiceForm settings={settings} onSettings={() => setView("settings")}
          key={draftVersion} onIssued={(invoice) => {
            setDraftVersion((version) => version + 1);
            const issuedYear = Number(invoice.issued_on.slice(0, 4));
            if (issuedYear === year) {
              setInvoices((previous) => [invoice, ...previous.filter((row) => row.id !== invoice.id)]);
            } else {
              setYear(issuedYear);
              setInvoices([]);
              setNext(null);
              load(undefined, false, issuedYear);
            }
            showInvoice(invoice);
          }} />
      </div>
      {view === "detail" && <InvoiceDetail key={selected.id} invoice={selected} today={settings.today} onUpdated={updateSelected} onDeleted={removeInvoice} />}
      {view === "list" && (
        <div className={sectionClass}>
          <div className="max-w-40">
            <SelectField label="Rechnungsjahr" value={year ?? ""} onChange={switchYear} disabled={loading}>
              {years.map((option) => <option key={option} value={option}>{option}</option>)}
            </SelectField>
          </div>
          {settings.setup_required && <p className="text-sm text-amber-200">{settings.setup_required}</p>}
          {loadError && <p role="alert" className="text-sm text-amber-200">{loadError}</p>}
          {invoices.length ? <div className="overflow-x-auto">
            <table className="w-full whitespace-nowrap text-left text-sm">
              <thead className="border-b border-white/15 text-white/65">
                <tr>{["Rechnung", "Empfänger", "Datum", "Betrag", "Status", ...(archived ? ["Download"] : [])].map((label) => <th scope="col" className="px-3 py-3 font-medium" key={label}>{label}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-white/10">{invoices.map((invoice) => (
                <tr key={invoice.id}>
                  <th scope="row" className="px-3 py-3 font-medium"><button type="button" className="text-teal-200 underline-offset-4 hover:underline" onClick={() => showInvoice(invoice)}>{invoice.number}</button></th>
                  <td className="px-3 py-3">{invoice.customer_company || invoice.customer_name}</td>
                  <td className="px-3 py-3">{dateLabel(invoice.issued_on)}</td>
                  <td className="px-3 py-3">{amount(invoice.total)}</td>
                  <td className="px-3 py-3"><PaymentStatus invoice={invoice} today={settings.today} /></td>
                  {archived && <td className="px-3 py-3">
                    <button type="button" className={secondary} onClick={() => downloadArchived(invoice)}
                      disabled={Boolean(downloading)} aria-label={`PDF ${invoice.number} herunterladen`}>
                      <Download size={16} /> PDF
                    </button>
                  </td>}
                </tr>
              ))}</tbody>
            </table>
          </div> : !loadError && <p role="status" className="text-sm text-white/60">
            {loading ? "Rechnungen werden geladen…" : archived ? "Keine archivierten Rechnungen." : "Noch keine Rechnungen vorhanden."}
          </p>}
          {(next || loadError) && <button className={secondary} type="button" disabled={loading} onClick={() => load(next || undefined)}>{loading ? "Wird geladen…" : loadError ? "Erneut laden" : "Ältere Rechnungen laden"}</button>}
        </div>
      )}
    </section>
  );
}
