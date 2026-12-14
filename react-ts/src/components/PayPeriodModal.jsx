import { useEffect, useState } from "react";
import { Modal, Form, Button, Alert } from "react-bootstrap";
import { FeedbackView } from "./FeedbackModal";
import { getPeriodsByContract } from "../api/contract_period";
import { openCashReceiptPrint, rentPeriodConcept } from "../utils/cashReceipt";

function parseISODate(value) {
  if (!value) return null;
  const [y, m, d] = String(value).slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return null;
  return new Date(y, m - 1, d);
}

function monthLabel(value) {
  const date = parseISODate(value);
  if (!date) return "—";
  const label = date.toLocaleDateString("es-AR", { month: "long", year: "numeric" });
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function todayIso() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function round2(value) {
  return Math.round(Number(value || 0) * 100) / 100;
}

function money(n) {
  return Number(n || 0).toLocaleString("es-AR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

const DEFAULT_DAILY_RATE = 2.5;

export default function PayPeriodModal({ show, onHide, period, onPay }) {
  const dueDate = parseISODate(period?.due_date);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const existingFee = Number(period?.late_fee_amount || 0);
  const remainingNow = Math.max(
    0,
    (period?.total_amount || 0) - (period?.amount_paid || 0)
  );
  const unpaidPrincipal = Math.max(0, remainingNow - existingFee);

  const [paymentData, setPaymentData] = useState({
    amount: remainingNow,
    method: "transferencia",
    reference: "",
    received_by: "DUENO",
    payment_date: todayIso(),
  });
  const paymentDay = parseISODate(paymentData.payment_date) || today;
  const daysOverdue =
    dueDate && dueDate < paymentDay
      ? Math.round((paymentDay - dueDate) / 86400000)
      : 0;
  const [overpayOpen, setOverpayOpen] = useState(false);
  const [overpayReason, setOverpayReason] = useState("");
  const [overpayNote, setOverpayNote] = useState("");
  const [overpayError, setOverpayError] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const [chargeLateFee, setChargeLateFee] = useState(false);
  const [feeMode, setFeeMode] = useState("daily");
  const [dailyRate, setDailyRate] = useState(DEFAULT_DAILY_RATE);
  const [customFee, setCustomFee] = useState("");
  const [alreadyPaid, setAlreadyPaid] = useState(false);
  const [exchangeMonths, setExchangeMonths] = useState(12);
  const [exchangeDescription, setExchangeDescription] = useState("");
  const [exchangeError, setExchangeError] = useState("");
  const [contractPeriods, setContractPeriods] = useState([]);
  const [applyDiscount, setApplyDiscount] = useState(false);
  const [discountAmount, setDiscountAmount] = useState("");
  const [discountNote, setDiscountNote] = useState("");
  const [discountError, setDiscountError] = useState("");

  const dailyFee = round2(
    unpaidPrincipal * (Number(dailyRate) || 0) / 100 * daysOverdue
  );
  const selectedFee = chargeLateFee
    ? feeMode === "custom"
      ? round2(Number(customFee) || 0)
      : dailyFee
    : existingFee;
  const remainingAfterFee = chargeLateFee
    ? round2(unpaidPrincipal + selectedFee)
    : remainingNow;
  const discountValue = applyDiscount ? round2(Number(discountAmount) || 0) : 0;
  const remainingToPay = Math.max(0, round2(remainingAfterFee - discountValue));

  useEffect(() => {
    if (!show) return;
    setPaymentData({
      amount: Math.max(
        0,
        (period?.total_amount || 0) - (period?.amount_paid || 0)
      ),
      method: "transferencia",
      reference: "",
      received_by: "DUENO",
      payment_date: todayIso(),
    });
    setOverpayOpen(false);
    setOverpayReason("");
    setOverpayNote("");
    setOverpayError("");
    setFeedback(null);
    setSaving(false);
    setChargeLateFee(false);
    setFeeMode("daily");
    setDailyRate(DEFAULT_DAILY_RATE);
    setCustomFee("");
    setAlreadyPaid(false);
    setExchangeMonths(12);
    setExchangeDescription("");
    setExchangeError("");
    setContractPeriods([]);
    setApplyDiscount(false);
    setDiscountAmount("");
    setDiscountNote("");
    setDiscountError("");
  }, [show]);

  const isExchange = paymentData.method === "intercambio" && !alreadyPaid;
  const contractId = period?.contract?.id || period?.contract_id;

  useEffect(() => {
    if (!show || !isExchange || !contractId) return;
    let cancelled = false;
    getPeriodsByContract(contractId)
      .then((rows) => {
        if (!cancelled) setContractPeriods(rows || []);
      })
      .catch(() => {
        if (!cancelled) setContractPeriods([]);
      });
    return () => {
      cancelled = true;
    };
  }, [show, isExchange, contractId]);

  useEffect(() => {
    if (!show) return;
    setPaymentData((prev) => ({ ...prev, amount: remainingToPay }));
  }, [show, chargeLateFee, feeMode, dailyRate, customFee, remainingToPay]);

  const extra = round2((paymentData.amount || 0) - remainingToPay);
  const isOverpay = extra > 0.009 && !isExchange;
  const monthsAsked = Math.max(1, Number(exchangeMonths) || 1);
  const fromHere = contractPeriods
    .filter((row) => String(row.start_date || "") >= String(period?.start_date || "").slice(0, 10))
    .sort((a, b) => String(a.start_date).localeCompare(String(b.start_date)));
  const exchangeWindow = fromHere.slice(0, monthsAsked);
  const exchangeBlocked = exchangeWindow.filter(
    (row) => row.payment_status === "PAGADO" || row.payment_status === "CONTRATO_TERMINADO"
  );
  const exchangeShort = contractPeriods.length > 0 && fromHere.length < monthsAsked;

  const submitPayment = async (payload) => {
    setSaving(true);
    try {
      await onPay(period.id, payload);
      setOverpayOpen(false);
      const exchange = payload.method === "intercambio";
      const method = String(payload.method || "").toLowerCase();
      const offerReceipt =
        !alreadyPaid &&
        !exchange &&
        (method === "efectivo" || method === "transferencia" || method === "cheque");
      setFeedback({
        variant: "success",
        title: alreadyPaid
          ? "Marcado como cobrado"
          : exchange
            ? "Intercambio registrado"
            : "Pago registrado",
        message: alreadyPaid
          ? "El período quedó PAGADO y no se registró una transferencia nueva."
          : exchange
            ? `Quedaron cubiertos ${payload.months} mes${payload.months === 1 ? "" : "es"}. No entra plata en efectivo ni transferencia.`
            : payload.discount_amount
              ? `El pago se registró con un descuento de $${money(payload.discount_amount)} en este mes.`
              : "El pago se registró correctamente.",
        amount: payload.amount,
        paymentDate: payload.payment_date,
        offerReceipt,
      });
    } catch (err) {
      setOverpayOpen(false);
      setFeedback({
        variant: "danger",
        title: "Error",
        message: err.message || "Error al registrar el pago.",
      });
    } finally {
      setSaving(false);
    }
  };

  const buildPayload = (base) => {
    const payload = { ...base };
    if (alreadyPaid) {
      payload.already_paid = true;
      payload.method = "carga_inicial";
      return payload;
    }
    if (payload.method === "intercambio") {
      payload.months = monthsAsked;
      payload.description = exchangeDescription.trim();
      payload.amount = 0;
      return payload;
    }
    if (chargeLateFee && daysOverdue > 0) {
      payload.apply_late_fee = true;
      payload.late_fee_mode = feeMode;
      payload.late_fee_daily_rate = Number(dailyRate) || DEFAULT_DAILY_RATE;
      if (feeMode === "custom") {
        payload.late_fee_amount = round2(Number(customFee) || 0);
      }
    }
    if (discountValue > 0) {
      payload.discount_amount = discountValue;
      payload.discount_note = discountNote.trim();
    }
    return payload;
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (isExchange) {
      if (exchangeDescription.trim().length < 3) {
        setExchangeError("Describí el intercambio. Por ejemplo: cochera por USD 10.000.");
        return;
      }
      if (exchangeShort) {
        setExchangeError(
          `Desde este mes el contrato tiene ${fromHere.length} período(s) y pediste ${monthsAsked}.`
        );
        return;
      }
      if (exchangeBlocked.length > 0) {
        setExchangeError("Hay un mes de ese rango que ya está cerrado. Achicá la cantidad.");
        return;
      }
      setExchangeError("");
      submitPayment(buildPayload(paymentData));
      return;
    }
    if (!alreadyPaid && applyDiscount) {
      if (discountValue <= 0) {
        setDiscountError("Cargá el monto del descuento.");
        return;
      }
      if (discountValue > remainingAfterFee + 0.009) {
        setDiscountError(`El descuento no puede superar el saldo del mes ($${money(remainingAfterFee)}).`);
        return;
      }
      if (discountNote.trim().length < 3) {
        setDiscountError("Indicá el motivo del descuento.");
        return;
      }
      setDiscountError("");
    }
    if (!alreadyPaid && isOverpay) {
      setOverpayOpen(true);
      return;
    }
    submitPayment(buildPayload(paymentData));
  };

  const confirmOverpay = () => {
    if (!overpayReason) {
      setOverpayError("Elegí el motivo del pago de más.");
      return;
    }
    if (overpayReason === "otro" && !overpayNote.trim()) {
      setOverpayError("Especificá por qué se pagó de más.");
      return;
    }
    setOverpayError("");
    submitPayment(
      buildPayload({
        ...paymentData,
        overpay_reason: overpayReason,
        overpay_note: overpayNote.trim() || undefined,
      })
    );
    setOverpayOpen(false);
  };

  const periodRent = period?.period_rent ?? period?.indexed_amount;
  const fullRent = period?.indexed_amount;
  const dueLabel = dueDate
    ? dueDate.toLocaleDateString("es-AR")
    : "—";

  return (
    <>
    <Modal show={show && !overpayOpen} onHide={feedback ? () => {
        const variant = feedback?.variant;
        setFeedback(null);
        if (variant !== "danger") onHide();
      } : onHide}>
      {feedback ? (
        <FeedbackView
          variant={feedback.variant}
          title={feedback.title}
          message={feedback.message}
          onGenerateReceipt={
            feedback.offerReceipt
              ? async () => {
                  try {
                    const contractId = period?.contract?.id;
                    const periods = contractId ? await getPeriodsByContract(contractId) : [];
                    openCashReceiptPrint({
                      payerName: period?.contract?.tenant?.name,
                      amount: feedback.amount,
                      currency: period?.contract?.currency,
                      concept: rentPeriodConcept(periods, period?.id),
                      floor: period?.contract?.property?.floor,
                      apartment: period?.contract?.property?.apartment,
                      direction: period?.contract?.property?.direction,
                      garageLabel: period?.contract?.garage_label,
                      periodDate: period?.start_date,
                      issuedAt: feedback.paymentDate || period?.start_date,
                    });
                  } catch (err) {
                    window.alert(err.message || "No se pudo generar el comprobante.");
                  }
                }
              : undefined
          }
          onClose={() => {
            const variant = feedback?.variant;
            setFeedback(null);
            if (variant !== "danger") {
              onHide();
            }
          }}
        />
      ) : (
      <>
      <Modal.Header closeButton>
        <Modal.Title>{isExchange ? "Registrar intercambio" : "Registrar Pago"}</Modal.Title>
      </Modal.Header>
      <Form onSubmit={handleSubmit}>
        <Modal.Body>
          {period?.is_prorated && (
            <Alert variant="info" className="small">
              <strong>Alquiler proporcional.</strong>{" "}
              {period.proration_note || "Este mes no se ocupa completo."}
              <div className="mt-2">
                Alquiler mensual: ${money(fullRent)}
                <br />
                Este período: ${money(periodRent)}
                <br />
                Total a pagar: ${money(period?.total_amount)}
              </div>
              Si pagás ese total, queda <strong>PAGADO</strong> (no es un pago parcial).
            </Alert>
          )}
          <p className="small text-muted mb-3">
            Vencimiento: <strong>{dueLabel}</strong>
            {daysOverdue > 0 && (
              <> · {daysOverdue} día{daysOverdue === 1 ? "" : "s"} de atraso</>
            )}
          </p>
          {period?.end_date && parseISODate(period.end_date) < today && (
            <Alert variant="info" className="small">
              <Form.Check
                type="checkbox"
                id="already-paid"
                label="Ya estaba cobrado (no registrar transferencia)"
                checked={alreadyPaid}
                onChange={(e) => {
                  setAlreadyPaid(e.target.checked);
                  if (e.target.checked) setChargeLateFee(false);
                }}
              />
              <Form.Text className="text-muted d-block">
                Marcá esto si el mes se había pagado antes de cargar el contrato.
                El período queda PAGADO y no suma al total de Transacciones.
              </Form.Text>
            </Alert>
          )}
          {daysOverdue > 0 && !alreadyPaid && !isExchange && (
            <Alert variant="warning" className="small">
              <Form.Check
                type="checkbox"
                id="charge-late-fee"
                label="Cobrar recargo por atraso"
                checked={chargeLateFee}
                onChange={(e) => setChargeLateFee(e.target.checked)}
              />
              <Form.Text className="text-muted d-block mb-2">
                Por defecto no se cobra. Si lo marcás, podés usar 2,5% por día o un monto fijo.
              </Form.Text>
              {chargeLateFee && (
                <>
                  <Form.Check
                    type="radio"
                    id="fee-daily"
                    name="feeMode"
                    className="mb-2"
                    label={`2,5% por día (${daysOverdue} × ${String(dailyRate).replace(".", ",")} % × $${money(unpaidPrincipal)} = $${money(dailyFee)})`}
                    checked={feeMode === "daily"}
                    onChange={() => setFeeMode("daily")}
                  />
                  {feeMode === "daily" && (
                    <Form.Group className="mb-2 ms-4">
                      <Form.Label className="small mb-1">% por día</Form.Label>
                      <Form.Control
                        type="number"
                        min="0"
                        step="0.1"
                        value={dailyRate}
                        onChange={(e) => setDailyRate(e.target.value)}
                        style={{ maxWidth: 120 }}
                      />
                    </Form.Group>
                  )}
                  <Form.Check
                    type="radio"
                    id="fee-custom"
                    name="feeMode"
                    className="mb-2"
                    label="Otro monto (lo estipulo yo)"
                    checked={feeMode === "custom"}
                    onChange={() => setFeeMode("custom")}
                  />
                  {feeMode === "custom" && (
                    <Form.Group className="mb-2 ms-4">
                      <Form.Label className="small mb-1">Recargo</Form.Label>
                      <Form.Control
                        type="number"
                        min="0"
                        step="0.01"
                        value={customFee}
                        onChange={(e) => setCustomFee(e.target.value)}
                        placeholder="Monto del recargo"
                      />
                    </Form.Group>
                  )}
                  <div>
                    Recargo: <strong>${money(selectedFee)}</strong>
                    {" · "}
                    Total a cobrar: <strong>${money(remainingAfterFee)}</strong>
                  </div>
                </>
              )}
            </Alert>
          )}
          {!alreadyPaid && (
            <>
          <Form.Group className="mb-3">
            <Form.Label>Fecha de pago</Form.Label>
            <Form.Control
              type="date"
              value={paymentData.payment_date}
              onChange={(e) => setPaymentData({
                ...paymentData,
                payment_date: e.target.value
              })}
              required
            />
            <Form.Text className="text-muted">
              {isExchange
                ? "El día del acuerdo, aunque lo cargues después."
                : "El día en que pagaron, aunque el comprobante llegue después."}
            </Form.Text>
          </Form.Group>
          {!isExchange && (
          <Alert variant="success" className="small">
            <Form.Check
              type="checkbox"
              id="apply-discount"
              label="Hacer un descuento este mes"
              checked={applyDiscount}
              onChange={(e) => {
                setDiscountError("");
                setApplyDiscount(e.target.checked);
              }}
            />
            <Form.Text className="text-muted d-block">
              Baja el total solo de este período. Los otros meses no cambian.
            </Form.Text>
            {applyDiscount && (
              <>
                <Form.Group className="mt-2 mb-2">
                  <Form.Label className="small mb-1">Monto del descuento</Form.Label>
                  <Form.Control
                    type="number"
                    min="0.01"
                    step="0.01"
                    max={remainingAfterFee}
                    value={discountAmount}
                    onChange={(e) => {
                      setDiscountError("");
                      setDiscountAmount(e.target.value);
                    }}
                    style={{ maxWidth: 200 }}
                  />
                </Form.Group>
                <Form.Group className="mb-2">
                  <Form.Label className="small mb-1">Motivo</Form.Label>
                  <Form.Control
                    type="text"
                    value={discountNote}
                    onChange={(e) => {
                      setDiscountError("");
                      setDiscountNote(e.target.value);
                    }}
                    placeholder="Pagó un arreglo de la canilla..."
                  />
                </Form.Group>
                {discountError && <div className="text-danger mb-1">{discountError}</div>}
                <div>
                  Saldo ${money(remainingAfterFee)} − descuento ${money(discountValue)} ={" "}
                  <strong>${money(remainingToPay)}</strong>
                </div>
              </>
            )}
          </Alert>
          )}
          {!isExchange && (
          <Form.Group className="mb-3">
            <Form.Label>Monto a Pagar</Form.Label>
            <Form.Control
              type="number"
              value={paymentData.amount}
              onChange={(e) => setPaymentData({
                ...paymentData,
                amount: parseFloat(e.target.value)
              })}
              min={applyDiscount && remainingToPay <= 0 ? "0" : "0.01"}
              step="0.01"
              required
            />
            <Form.Text className="text-muted">
              Saldo de este período: ${money(remainingToPay)}
              {discountValue > 0 && " (con descuento)"}
            </Form.Text>
          </Form.Group>
          )}
          
          <Form.Group className="mb-3">
            <Form.Label>Método de Pago</Form.Label>
            <Form.Select
              value={paymentData.method}
              onChange={(e) => {
                setExchangeError("");
                setPaymentData({
                  ...paymentData,
                  method: e.target.value
                });
              }}
              required
            >
              <option value="transferencia">Transferencia</option>
              <option value="efectivo">Efectivo</option>
              <option value="cheque">Cheque</option>
              <option value="intercambio">Intercambio (sin plata)</option>
            </Form.Select>
          </Form.Group>

          {isExchange && (
            <Alert variant="info" className="small">
              El inquilino no paga en efectivo ni transferencia. Estos meses quedan
              <strong> PAGADOS</strong> por el intercambio y no suman en el total de Transacciones.
              <Form.Group className="mt-3 mb-2">
                <Form.Label>Qué se intercambió</Form.Label>
                <Form.Control
                  as="textarea"
                  rows={2}
                  maxLength={100}
                  value={exchangeDescription}
                  onChange={(e) => {
                    setExchangeError("");
                    setExchangeDescription(e.target.value);
                  }}
                  placeholder="Cochera por USD 10.000"
                  required
                />
              </Form.Group>
              <Form.Group className="mb-2">
                <Form.Label>Meses que cubre</Form.Label>
                <Form.Control
                  type="number"
                  min="1"
                  max="36"
                  value={exchangeMonths}
                  onChange={(e) => {
                    setExchangeError("");
                    setExchangeMonths(e.target.value);
                  }}
                  required
                  style={{ maxWidth: 120 }}
                />
                <Form.Text className="text-muted">
                  Desde {monthLabel(period?.start_date)}. Cada mes queda cubierto por el saldo de hoy,
                  impuestos incluidos. Si falta un impuesto o un índice, cargalo antes.
                </Form.Text>
              </Form.Group>
              {exchangeError && <Alert variant="danger" className="py-2">{exchangeError}</Alert>}
              {exchangeWindow.length > 0 && (
                <ul className="mb-0">
                  {exchangeWindow.map((row) => {
                    const balance = Math.max(0, (row.total_amount || 0) - (row.amount_paid || 0));
                    const closed = row.payment_status === "PAGADO" || row.payment_status === "CONTRATO_TERMINADO";
                    return (
                      <li key={row.id}>
                        {monthLabel(row.start_date)} · ${money(balance)}
                        {closed ? " · ya está cerrado" : ""}
                      </li>
                    );
                  })}
                </ul>
              )}
              {exchangeShort && (
                <div className="text-danger mt-2">
                  Desde este mes hay {fromHere.length} período(s) y pediste {monthsAsked}.
                </div>
              )}
            </Alert>
          )}

          <Form.Group className="mb-3">
            <Form.Label>{isExchange ? "¿Quién recibió el intercambio?" : "¿Quién cobró?"}</Form.Label>
            <Form.Select
              value={paymentData.received_by}
              onChange={(e) => setPaymentData({
                ...paymentData,
                received_by: e.target.value
              })}
              required
            >
              <option value="DUENO">El dueño (le pagaron directo)</option>
              <option value="INTERMEDIARIO">Yo / intermediario (después se lo paso al dueño)</option>
            </Form.Select>
            <Form.Text className="text-muted">
              {isExchange
                ? "No hay plata para rendir. Queda asentado quién recibió lo que se intercambió."
                : "El método es cómo pagó el inquilino. Esto es quién tiene la plata."}
            </Form.Text>
          </Form.Group>
          
          {!isExchange && (
          <Form.Group className="mb-3">
            <Form.Label>Nota / referencia</Form.Label>
            <Form.Control
              type="text"
              value={paymentData.reference}
              onChange={(e) => setPaymentData({
                ...paymentData,
                reference: e.target.value
              })}
              placeholder="Comprobante, observación..."
            />
          </Form.Group>
          )}
            </>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={onHide} disabled={saving}>
            Cancelar
          </Button>
          <Button variant="primary" type="submit" disabled={saving}>
            {saving
              ? "Guardando..."
              : alreadyPaid
                ? "Marcar como ya cobrado"
                : isExchange
                  ? "Registrar intercambio"
                  : "Registrar Pago"}
          </Button>
        </Modal.Footer>
      </Form>
      </>
      )}
    </Modal>

    <Modal show={overpayOpen} onHide={() => setOverpayOpen(false)} centered>
      <Modal.Header closeButton>
        <Modal.Title>Se está pagando de más</Modal.Title>
      </Modal.Header>
      <Modal.Body>
        <Alert variant="warning" className="small">
          Saldo del período: ${money(remainingToPay)}
          <br />
          Monto cargado: ${money(paymentData.amount)}
          <br />
          Excedente: <strong>${money(extra)}</strong>
        </Alert>
        <p className="mb-2">¿Cuál es el motivo?</p>
        {overpayError && <Alert variant="danger" className="py-2">{overpayError}</Alert>}
        <Form.Check
          type="radio"
          id="overpay-adelanto"
          name="overpayReason"
          label="Adelanto: se cubre este mes y el resto va al mes siguiente"
          checked={overpayReason === "adelanto"}
          onChange={() => setOverpayReason("adelanto")}
          className="mb-2"
        />
        <Form.Check
          type="radio"
          id="overpay-otro"
          name="overpayReason"
          label="Otro (especificar)"
          checked={overpayReason === "otro"}
          onChange={() => setOverpayReason("otro")}
          className="mb-2"
        />
        {overpayReason === "otro" && (
          <Form.Control
            as="textarea"
            rows={3}
            className="mt-2"
            placeholder="¿Por qué se pagó de más?"
            value={overpayNote}
            onChange={(e) => setOverpayNote(e.target.value)}
          />
        )}
      </Modal.Body>
      <Modal.Footer>
        <Button variant="outline-secondary" onClick={() => setOverpayOpen(false)} disabled={saving}>
          Cancelar
        </Button>
        <Button variant="primary" onClick={confirmOverpay} disabled={saving}>
          {saving ? "Guardando..." : "Confirmar"}
        </Button>
      </Modal.Footer>
    </Modal>
    </>
  );
}
