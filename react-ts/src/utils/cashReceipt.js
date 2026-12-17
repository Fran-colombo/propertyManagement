import { amountToSpanish } from "./numberToSpanish";
import { getReceiptSignature } from "../api/settings";
import { mediaUrl } from "./mediaUrl";

const MONTHS = [
  "enero",
  "febrero",
  "marzo",
  "abril",
  "mayo",
  "junio",
  "julio",
  "agosto",
  "septiembre",
  "octubre",
  "noviembre",
  "diciembre",
];

function parseISODate(value) {
  if (!value) return new Date();
  if (value instanceof Date) return value;
  const [y, m, d] = String(value).slice(0, 10).split("-").map(Number);
  if (!y || !m) return new Date();
  return new Date(y, m - 1, d || 1);
}

function isDollars(currency) {
  const value = String(currency || "PESOS").toUpperCase();
  return value === "DOLARES" || value === "USD" || value === "DOLAR";
}

function formatMoney(amount, currency) {
  const n = Number(amount || 0);
  const prefix = isDollars(currency) ? "U$S" : "$";
  return `${prefix} ${n.toLocaleString("es-AR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function rosarioDate(date = new Date()) {
  const d = parseISODate(date);
  return `Rosario, ${d.getDate()} de ${MONTHS[d.getMonth()]} de ${d.getFullYear()}`;
}

export function monthYearLabel(date) {
  const d = parseISODate(date);
  return `${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
}

export function unitBuildingLabel({ floor, apartment, direction, garageLabel } = {}) {
  const unitParts = [];
  if (garageLabel) unitParts.push(garageLabel);
  if (floor) unitParts.push(`Piso ${floor}`);
  if (apartment) unitParts.push(`Depto ${apartment}`);
  const unidad = unitParts.length ? unitParts.join(" / ") : "unidad";
  const edificio = direction || garageLabel || "sin dirección";
  return { unidad, edificio };
}

function receiptParts(data = {}) {
  const currencyWord = isDollars(data.currency) ? "dólares" : "pesos";
  const { unidad, edificio } = unitBuildingLabel(data);
  return {
    dateLine: rosarioDate(data.issuedAt),
    payerName: data.payerName || "—",
    amountWords: `${currencyWord} ${amountToSpanish(data.amount)} (${formatMoney(data.amount, data.currency)})`,
    concept: data.concept || "pago",
    unidad,
    edificio,
    month: monthYearLabel(data.periodDate),
  };
}

export function buildCashReceiptText(data = {}) {
  const p = receiptParts(data);
  return [
    p.dateLine,
    "",
    `Recibí de ${p.payerName} la suma de ${p.amountWords} en concepto de ${p.concept}, unidad ${p.unidad}, edificio ${p.edificio}, mes ${p.month}.`,
  ].join("\n");
}

/** Misma redacción arriba y abajo: las dos copias del recibo son idénticas. */
export function buildClientReceiptText(data = {}) {
  return buildCashReceiptText(data);
}

export function saleInstallmentConcept(sale, installment, _opts = {}) {
  const kind = String(installment?.kind || "cuota").toLowerCase();
  if (kind === "adelanto") return "pago de saldo anticipo";
  const cuotas = (sale?.installments || []).filter(
    (row) => String(row.kind || "cuota").toLowerCase() !== "adelanto"
  );
  const index = cuotas.findIndex((row) => row.id === installment?.id);
  const n = index >= 0 ? index + 1 : 1;
  const total = Math.max(cuotas.length, 1);
  return `pago de cuota ${n}/${total}`;
}

/** Parse "Incluye adelanto de $3.00 a las siguientes." from installment notes. */
export function saleAdvanceFromNotes(notes) {
  const match = String(notes || "").match(
    /Incluye adelanto de \$?([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{2})|[0-9]+(?:\.[0-9]{2})?)/i
  );
  if (!match) return 0;
  return Math.round(parseFloat(match[1].replace(/,/g, "")) * 100) / 100 || 0;
}

/** True if this history row is only the leftover applied to a later cuota. */
export function isSaleAdelantoFragment(payment) {
  return /Adelanto\.\s*Sobra de la cuota vto/i.test(String(payment?.notes || ""));
}

function dueIso(value) {
  return value ? String(value).slice(0, 10) : "";
}

/** Plata que se aplicó después como adelanto a otras cuotas, misma entrega. */
export function saleLinkedAdelantoTotal(sale, sourceDueDate) {
  const iso = dueIso(sourceDueDate);
  if (!iso) return 0;
  let total = 0;
  for (const inst of sale?.installments || []) {
    for (const row of inst.payments || []) {
      const notes = String(row.notes || "");
      if (!isSaleAdelantoFragment(row)) continue;
      if (!notes.includes(iso)) continue;
      total += Number(row.amount || 0);
    }
  }
  return Math.round(total * 100) / 100;
}

function sortedSaleCuotas(sale) {
  return (sale?.installments || [])
    .filter((row) => String(row.kind || "cuota").toLowerCase() !== "adelanto")
    .slice()
    .sort((a, b) => String(a.due_date || "").localeCompare(String(b.due_date || "")));
}

/** Sobrante aplicado a la cuota siguiente (ej. 3 de 900) aunque no haya nota de historial. */
export function saleNextCuotaAdelantoLeftover(sale, installment) {
  const cuotas = sortedSaleCuotas(sale);
  const idx = cuotas.findIndex((row) => row.id === installment?.id);
  if (idx < 0 || idx >= cuotas.length - 1) return 0;
  const next = cuotas[idx + 1];
  const nextPaid = Math.round(Number(next.amount_paid || 0) * 100) / 100;
  const nextAmount = Math.round(Number(next.amount || 0) * 100) / 100;
  if (nextPaid <= 0.009) return 0;
  // Solo el adelanto parcial: no una cuota siguiente cobrada entera.
  if (nextPaid + 0.009 >= nextAmount) return 0;
  const fragments = (next.payments || []).filter(isSaleAdelantoFragment);
  if (fragments.length > 0) {
    return Math.round(
      fragments.reduce((sum, row) => sum + Number(row.amount || 0), 0) * 100
    ) / 100;
  }
  // Sin historial etiquetado: parcial chico en la siguiente = sobrante de esta entrega.
  const thisAmount = Math.round(Number(installment?.amount || 0) * 100) / 100;
  const maxLeftover = Math.max(50, Math.round(thisAmount * 0.2 * 100) / 100);
  if (nextPaid > maxLeftover + 0.009) return 0;
  return nextPaid;
}

/**
 * Plata que nos dieron en esa entrega (ej. 900), aunque el sistema haya
 * asentado 897 acá y 3 en la cuota siguiente. Un solo recibo por esa plata.
 */
export function saleCashReceivedForPayment(sale, installment, payment, opts = {}) {
  if (opts.amount != null) {
    return Math.round(Number(opts.amount) * 100) / 100;
  }
  const base = Math.round(Number(payment?.amount ?? installment?.amount_paid ?? 0) * 100) / 100;
  const linked = saleLinkedAdelantoTotal(sale, installment?.due_date);
  const fromNote = saleAdvanceFromNotes(payment?.notes || installment?.notes);
  const nextLeftover = saleNextCuotaAdelantoLeftover(sale, installment);
  const extra = Math.max(linked, fromNote, nextLeftover);
  return Math.round((base + Math.max(0, extra)) * 100) / 100;
}

/**
 * Recibo por la plata de la entrega. El concepto no desglosa.
 */
export function salePaymentReceiptFields(sale, installment, payment, opts = {}) {
  const paid = saleCashReceivedForPayment(sale, installment, payment, opts);
  return {
    amount: paid,
    concept: saleInstallmentConcept(sale, installment),
    issuedAt: payment?.date || opts.issuedAt || installment?.paid_at || installment?.due_date,
  };
}

/** @deprecated Prefer salePaymentReceiptFields per payment row. */
export function saleCashReceiptFields(sale, installment, opts = {}) {
  const payment = {
    amount: opts.amount,
    date: opts.issuedAt,
    notes: installment?.notes,
  };
  if (opts.amount == null) {
    payment.amount = Number(installment?.amount_paid || installment?.amount || 0);
  }
  return salePaymentReceiptFields(sale, installment, payment, opts);
}

/** Receipt is dated on the day it was paid; the "mes" line follows the cuota due date. */
export function saleReceiptDates(sale, installment) {
  const due = installment?.due_date || null;
  const paid = installment?.paid_at || null;
  const sold = sale?.sale_date || null;
  return {
    periodDate: due || paid || sold,
    issuedAt: paid || due || sold,
  };
}

export function rentPeriodConcept(periods, periodId) {
  const list = [...(periods || [])].sort((a, b) =>
    String(a.start_date || "").localeCompare(String(b.start_date || ""))
  );
  const index = list.findIndex((row) => row.id === periodId);
  const n = index >= 0 ? index + 1 : 1;
  const total = Math.max(list.length, 1);
  return `pago de cuota ${n}/${total}`;
}

function splitReceipt(text) {
  const [dateLine = "", , body = ""] = String(text).split("\n");
  return { dateLine, body };
}

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function receiptBlockHtml({ dateLine, body, signatureUrl }) {
  const collector = signatureUrl
    ? `<div class="sign-block">
        <img class="sign-img" src="${escapeHtml(signatureUrl)}" alt="Firma de quien recibe" />
        <div class="sign-label">Recibí</div>
      </div>`
    : `<div class="sign-block">
        <div class="sign-line">Firma de quien recibe: ______________________________</div>
      </div>`;
  return `
  <section class="receipt">
    <div class="inner">
      <h1>RECIBO</h1>
      <div class="date">${escapeHtml(dateLine)}</div>
      <p class="body">${escapeHtml(body)}</p>
      ${collector}
      <div class="sign-block">
        <div class="sign-line">Firma del locador: ______________________________</div>
      </div>
    </div>
  </section>`;
}

export async function openCashReceiptPrint(data) {
  const text = typeof data === "string" ? data : buildCashReceiptText(data);
  const archive = splitReceipt(text);
  const client = splitReceipt(text);
  let signatureUrl = null;
  try {
    const info = await getReceiptSignature();
    if (info?.path) signatureUrl = mediaUrl(info.path);
  } catch (_) {
    signatureUrl = null;
  }
  const html = `<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <title>Recibo</title>
  <style>
    @page { size: A4 portrait; margin: 0; }
    * { box-sizing: border-box; }
    html, body { margin: 0; padding: 0; }
    body {
      font-family: "Times New Roman", Times, serif;
      background: #e8eef4;
      color: #111;
    }
    .toolbar {
      width: 210mm;
      margin: 16px auto 0;
      text-align: center;
    }
    .toolbar button {
      background: #1b4f8a;
      color: #fff;
      border: 0;
      border-radius: 6px;
      padding: 10px 18px;
      font-size: 14px;
      font-family: "Segoe UI", Arial, sans-serif;
      cursor: pointer;
    }
    .sheet {
      width: 210mm;
      height: 297mm;
      margin: 12px auto 24px;
      background: #fff;
      border: 1px solid #d5dde6;
      box-shadow: 0 12px 32px rgba(20, 40, 70, 0.12);
      display: flex;
      flex-direction: column;
    }
    .receipt {
      flex: 1 1 50%;
      height: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 18mm 22mm;
    }
    .inner {
      width: 100%;
      max-width: 160mm;
      text-align: center;
    }
    .cut {
      flex: 0 0 auto;
      margin: 0 12mm;
      border: 0;
      border-top: 1px dashed #8a97a6;
    }
    h1 {
      font-size: 22pt;
      font-weight: 700;
      letter-spacing: 0.18em;
      margin: 0 0 14px;
    }
    .date {
      font-size: 12pt;
      font-style: italic;
      margin-bottom: 18px;
    }
    .body {
      font-size: 12pt;
      line-height: 1.55;
      margin: 0 auto;
      text-align: center;
    }
    .sign-block {
      margin-top: 18px;
    }
    .sign-img {
      display: block;
      margin: 0 auto 4px;
      max-height: 28mm;
      max-width: 70mm;
      object-fit: contain;
    }
    .sign-label,
    .sign-line {
      font-size: 12pt;
    }
    .sign-label {
      font-style: italic;
    }
    @media print {
      body { background: #fff; }
      .toolbar { display: none; }
      .sheet {
        margin: 0;
        border: 0;
        box-shadow: none;
        width: 210mm;
        height: 297mm;
      }
      .receipt { break-inside: avoid; page-break-inside: avoid; }
    }
  </style>
</head>
<body>
  <div class="toolbar">
    <button onclick="window.print()">Imprimir</button>
  </div>
  <div class="sheet">
    ${receiptBlockHtml({ ...archive, signatureUrl })}
    <hr class="cut" />
    ${receiptBlockHtml({ ...client, signatureUrl })}
  </div>
</body>
</html>`;
  const popup = window.open("", "_blank");
  if (!popup) {
    throw new Error("El navegador bloqueó la ventana de impresión. Permití pop-ups y reintentá.");
  }
  popup.document.write(html);
  popup.document.close();
  popup.focus();
}
