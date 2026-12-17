import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  Form,
  InputGroup,
  Modal,
  Pagination,
  Row,
  Spinner,
  Table,
} from "react-bootstrap";
import { Calendar, Pencil, Search } from "react-bootstrap-icons";
import {
  addSaleInstallment,
  collectSaleInstallment,
  deleteSaleInstallment,
  getSale,
  getSales,
  shiftSaleDueDates,
  updateSaleBuyerContact,
  updateSaleInstallment,
  uploadSaleDocument,
} from "../api/sale";
import { mediaUrl } from "../utils/mediaUrl";
import { updateProperty } from "../api/property";
import FeedbackModal from "../components/FeedbackModal";
import {
  isSaleAdelantoFragment,
  openCashReceiptPrint,
  salePaymentReceiptFields,
  saleReceiptDates,
} from "../utils/cashReceipt";
import { downloadSalesReport, fetchAllSales } from "../utils/salesExport";

const PAGE_SIZE = 20;

function currentMonthValue() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
}

function shiftMonth(value, delta) {
  const [y, m] = (value || currentMonthValue()).split("-").map(Number);
  const date = new Date(y, m - 1 + delta, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

function saleGarageLabel(sale) {
  return sale?.garage_number ? `Garage N° ${sale.garage_number}` : undefined;
}

function isDollars(currency) {
  return String(currency || "PESOS").toUpperCase() === "DOLARES";
}

function money(amount, currency) {
  const prefix = isDollars(currency) ? "U$S" : "$";
  return `${prefix} ${Number(amount || 0).toLocaleString("es-AR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function statusBadge(status) {
  const value = String(status || "").toUpperCase();
  if (value === "PAGADA") return <Badge bg="success">Pagada</Badge>;
  if (value === "PARCIAL") return <Badge bg="warning" text="dark">Parcial</Badge>;
  return <Badge bg="secondary">Pendiente</Badge>;
}

function installmentSummary(sale) {
  const list = sale.installments || [];
  const paid = list.filter((inst) => Number(inst.remaining) <= 0.009).length;
  return `${list.length} cuota${list.length === 1 ? "" : "s"} · ${paid} cobrada${paid === 1 ? "" : "s"}`;
}

function todayISO() {
  const t = new Date();
  return `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
}

function isAdvance(inst) {
  return String(inst?.kind || "").toLowerCase() === "adelanto";
}

function nextPendingInstallment(sale) {
  return (sale.installments || [])
    .filter((inst) => Number(inst.remaining) > 0.009)
    .sort((a, b) => {
      const rank = (isAdvance(a) ? 0 : 1) - (isAdvance(b) ? 0 : 1);
      if (rank !== 0) return rank;
      return String(a.due_date).localeCompare(String(b.due_date));
    })[0] || null;
}

function kindBadge(inst) {
  if (isAdvance(inst)) return <Badge bg="info">Saldo anticipo</Badge>;
  return <Badge bg="light" text="dark">Cuota</Badge>;
}

function isOverdue(inst) {
  return inst && String(inst.due_date).slice(0, 10) < todayISO();
}

function isoDay(value) {
  return value ? String(value).slice(0, 10) : "";
}

function lastOtherCuotaDue(sale, exceptId) {
  const dates = (sale?.installments || [])
    .filter(
      (row) =>
        row.id !== exceptId &&
        String(row.kind || "cuota").toLowerCase() !== "adelanto"
    )
    .map((row) => isoDay(row.due_date))
    .filter(Boolean)
    .sort();
  return dates[dates.length - 1] || null;
}

function isLastCuota(sale, inst) {
  const last = lastOtherCuotaDue(sale, inst?.id);
  if (!last) return true;
  return isoDay(inst?.due_date) >= last;
}

function whatsappUrl(phone) {
  let digits = String(phone || "").replace(/\D/g, "");
  if (!digits) return null;
  if (digits.startsWith("549")) return `https://wa.me/${digits}`;
  if (digits.startsWith("54")) digits = digits.slice(2);
  digits = digits.replace(/^0/, "");
  if (digits.length === 12) {
    const at = [3, 2, 4].find((p) => digits.slice(p, p + 2) === "15");
    if (at !== undefined) digits = digits.slice(0, at) + digits.slice(at + 2);
  }
  return `https://wa.me/549${digits}`;
}

function BuyerContactLinks({ sale }) {
  const phone = sale?.buyer_phone;
  const email = sale?.buyer_email;
  if (!phone && !email) return null;
  const wa = whatsappUrl(phone);
  return (
    <div className="small">
      {phone && (
        <div>
          <span className="user-select-all">{phone}</span>
          {wa && (
            <>
              {" · "}
              <a href={wa} target="_blank" rel="noreferrer">Chat de WhatsApp</a>
            </>
          )}
        </div>
      )}
      {email && (
        <div>
          <a href={`mailto:${email}`}>{email}</a>
        </div>
      )}
    </div>
  );
}

function formatDueDay(value) {
  const day = isoDay(value);
  if (!day) return "—";
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("es-AR");
}

export default function Sales() {
  const [items, setItems] = useState([]);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [searchParams] = useSearchParams();
  const initialQuery = (searchParams.get("q") || "").trim();
  const [searchTerm, setSearchTerm] = useState(initialQuery);
  const [debouncedSearch, setDebouncedSearch] = useState(initialQuery);
  const [uploadingSaleId, setUploadingSaleId] = useState(null);
  const docInput = useRef(null);
  const docTarget = useRef(null);
  const [dateFilter, setDateFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [managingFilter, setManagingFilter] = useState("");
  const [collectFilter, setCollectFilter] = useState(initialQuery ? "" : "pending");
  const [pendingSales, setPendingSales] = useState(0);
  const [pendingInstallments, setPendingInstallments] = useState(0);
  const [overdueInstallments, setOverdueInstallments] = useState(0);
  const [cuotasSale, setCuotasSale] = useState(null);
  const [payTarget, setPayTarget] = useState(null);
  const [payForm, setPayForm] = useState({
    amount: "",
    method: "transferencia",
    received_by: "DUENO",
    notes: "",
    paid_at: todayISO(),
  });
  const [saving, setSaving] = useState(false);
  const [overpayOpen, setOverpayOpen] = useState(false);
  const [overpayReason, setOverpayReason] = useState("");
  const [overpayNote, setOverpayNote] = useState("");
  const [overpayError, setOverpayError] = useState("");
  const [feedback, setFeedback] = useState(null);
  const [addressSale, setAddressSale] = useState(null);
  const [addressForm, setAddressForm] = useState({
    direction: "",
    floor: "",
    apartment: "",
  });
  const [addressError, setAddressError] = useState("");
  const [addressSaving, setAddressSaving] = useState(false);
  const [contactSale, setContactSale] = useState(null);
  const [contactForm, setContactForm] = useState({ buyer_phone: "", buyer_email: "" });
  const [contactError, setContactError] = useState("");
  const [contactSaving, setContactSaving] = useState(false);
  const [dueDateSavingId, setDueDateSavingId] = useState(null);
  const [dueDateError, setDueDateError] = useState("");
  const [editingDueId, setEditingDueId] = useState(null);
  const [editingAmountId, setEditingAmountId] = useState(null);
  const [editingPaidId, setEditingPaidId] = useState(null);
  const [editingPaidAtId, setEditingPaidAtId] = useState(null);
  const [shiftingPlan, setShiftingPlan] = useState(false);
  const [newCuota, setNewCuota] = useState({
    due_date: todayISO(),
    amount: "",
    kind: "cuota",
  });
  const [addingCuota, setAddingCuota] = useState(false);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(searchTerm.trim()), 400);
    return () => clearTimeout(t);
  }, [searchTerm]);

  useEffect(() => {
    setPage(1);
  }, [debouncedSearch, dateFilter, statusFilter, managingFilter, collectFilter]);

  const load = async () => {
    try {
      setLoading(true);
      setError("");
      const data = await getSales({
        page,
        pageSize: PAGE_SIZE,
        q: debouncedSearch || undefined,
        status: statusFilter || undefined,
        keepManaging: managingFilter || undefined,
        month: dateFilter || undefined,
        collect: collectFilter || undefined,
      });
      setItems(data?.items || []);
      setTotal(data?.total || 0);
      setPages(data?.pages || 0);
      setPendingSales(data?.pending_sales || 0);
      setPendingInstallments(data?.pending_installments || 0);
      setOverdueInstallments(data?.overdue_installments || 0);
      if (cuotasSale) {
        const updated = (data?.items || []).find((sale) => sale.id === cuotasSale.id);
        if (updated) setCuotasSale(updated);
      }
    } catch (err) {
      setError(err.message || "No se pudieron cargar las ventas");
      setItems([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [page, debouncedSearch, dateFilter, statusFilter, managingFilter, collectFilter]);

  const pickDocument = (sale) => {
    docTarget.current = sale;
    if (docInput.current) {
      docInput.current.value = "";
      docInput.current.click();
    }
  };

  const handleDocument = async (e) => {
    const file = e.target.files?.[0];
    const sale = docTarget.current;
    if (!file || !sale) return;
    setUploadingSaleId(sale.id);
    setError("");
    try {
      await uploadSaleDocument(sale.id, file);
      await load();
    } catch (err) {
      setError(err.message || "No se pudo adjuntar el contrato de venta.");
    } finally {
      setUploadingSaleId(null);
      docTarget.current = null;
    }
  };

  const openPay = (sale, inst) => {
    setPayTarget({ sale, inst });
    setOverpayOpen(false);
    setOverpayReason("");
    setOverpayNote("");
    setOverpayError("");
    setPayForm({
      amount: String(inst.remaining),
      method: "transferencia",
      received_by: "DUENO",
      notes: "",
      paid_at: todayISO(),
    });
  };

  const extraPay = () => {
    if (!payTarget) return 0;
    return Math.round((Number(payForm.amount) - Number(payTarget.inst.remaining || 0)) * 100) / 100;
  };

  const sendCollect = async (overpay) => {
    if (!payTarget) return;
    const target = payTarget;
    const amount = Number(payForm.amount);
    const method = payForm.method;
    setSaving(true);
    try {
      const updated = await collectSaleInstallment(target.sale.id, target.inst.id, {
        amount,
        method,
        received_by: payForm.received_by,
        notes: payForm.notes.trim() || undefined,
        paid_at: payForm.paid_at || undefined,
        overpay_reason: overpay?.reason,
        overpay_note: overpay?.note,
      });
      setOverpayOpen(false);
      setPayTarget(null);
      setCuotasSale(updated);
      await load();
      const methodNorm = String(method).toLowerCase();
      if (
        methodNorm === "efectivo" ||
        methodNorm === "transferencia" ||
        methodNorm === "cheque"
      ) {
        const inst = (updated.installments || []).find((row) => row.id === target.inst.id) || target.inst;
        const remainingBefore = Number(target.inst.remaining || 0);
        const advanceAmount =
          overpay?.reason === "adelanto"
            ? Math.round((amount - remainingBefore) * 100) / 100
            : 0;
        const cuotaAmount =
          advanceAmount > 0.009
            ? Math.round(remainingBefore * 100) / 100
            : Math.round(Number(inst.amount_paid || amount) * 100) / 100;
        setFeedback({
          variant: "success",
          title: "Pago registrado",
          message:
            advanceAmount > 0.009
              ? `Se cobraron ${amount}. ${cuotaAmount} a esta cuota y ${advanceAmount} de adelanto a la próxima.`
              : "El cobro se registró correctamente.",
          receipt: {
            sale: updated,
            inst,
            amount,
            cuotaAmount,
            advanceAmount: advanceAmount > 0.009 ? advanceAmount : 0,
            paidAt: payForm.paid_at || undefined,
          },
        });
      }
    } catch (err) {
      if (overpayOpen) {
        setOverpayError(err.message || "No se pudo registrar el cobro");
      } else {
        setError(err.message || "No se pudo registrar el cobro");
      }
    } finally {
      setSaving(false);
    }
  };

  const submitPay = async (e) => {
    e.preventDefault();
    if (!payTarget) return;
    const extra = extraPay();
    if (extra > 0.009) {
      setOverpayReason("");
      setOverpayNote("");
      setOverpayError("");
      setOverpayOpen(true);
      return;
    }
    await sendCollect();
  };

  const confirmOverpay = async () => {
    if (!overpayReason) {
      setOverpayError("Elegí un motivo.");
      return;
    }
    if (overpayReason === "otro" && !overpayNote.trim()) {
      setOverpayError("Especificá por qué se pagó de más.");
      return;
    }
    await sendCollect({ reason: overpayReason, note: overpayNote.trim() });
  };

  const openContactEdit = (sale) => {
    setContactSale(sale);
    setContactError("");
    setContactForm({
      buyer_phone: sale.buyer_phone || "",
      buyer_email: sale.buyer_email || "",
    });
  };

  const submitContact = async (e) => {
    e.preventDefault();
    if (!contactSale) return;
    setContactSaving(true);
    setContactError("");
    try {
      await updateSaleBuyerContact(contactSale.id, {
        buyer_phone: contactForm.buyer_phone.trim() || null,
        buyer_email: contactForm.buyer_email.trim() || null,
      });
      setContactSale(null);
      await load();
    } catch (err) {
      setContactError(err.message || "No se pudo guardar el contacto");
    } finally {
      setContactSaving(false);
    }
  };

  const openAddressEdit = (sale) => {
    setAddressSale(sale);
    setAddressError("");
    setAddressForm({
      direction: sale.property_address || "",
      floor: sale.property_floor || "",
      apartment: sale.property_apartment || "",
    });
  };

  const submitAddress = async (e) => {
    e.preventDefault();
    if (!addressSale) return;
    const direction = addressForm.direction.trim();
    if (!direction) {
      setAddressError("La dirección no puede estar vacía.");
      return;
    }
    setAddressSaving(true);
    setAddressError("");
    try {
      await updateProperty(addressSale.property_id, {
        direction,
        floor: addressForm.floor.trim() || null,
        apartment: addressForm.apartment.trim() || null,
      });
      setAddressSale(null);
      await load();
      setFeedback({
        variant: "success",
        title: "Dirección actualizada",
        message: "La propiedad se corrigió. Ventas, recibos y caja van a mostrar la nueva dirección.",
      });
    } catch (err) {
      setAddressError(err.message || "No se pudo actualizar la dirección");
    } finally {
      setAddressSaving(false);
    }
  };

  const applyDueDate = async (inst, dueDate, extra = {}) => {
    if (!cuotasSale || !inst) return;
    if (!extra.move_to_end && !extra.reset_payment && (!dueDate || isoDay(inst.due_date) === dueDate)) {
      setEditingDueId(null);
      return;
    }
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const payload = extra.move_to_end
        ? { move_to_end: true }
        : extra.reset_payment
        ? { reset_payment: true }
        : { due_date: dueDate };
      const updated = await updateSaleInstallment(cuotasSale.id, inst.id, payload);
      setCuotasSale(updated);
      setEditingDueId(null);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo cambiar el vencimiento");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const applyAmount = async (inst, rawAmount) => {
    if (!cuotasSale || !inst) return;
    const amount = Math.round(Number(rawAmount) * 100) / 100;
    if (!amount || amount <= 0) {
      setDueDateError("Indicá un monto mayor a 0.");
      return;
    }
    if (Math.abs(amount - Number(inst.amount || 0)) < 0.009) {
      setEditingAmountId(null);
      return;
    }
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const updated = await updateSaleInstallment(cuotasSale.id, inst.id, { amount });
      setCuotasSale(updated);
      setEditingAmountId(null);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo cambiar el monto");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const applyKind = async (inst, kind) => {
    if (!cuotasSale || !inst) return;
    const next = kind === "adelanto" ? "adelanto" : "cuota";
    const current = isAdvance(inst) ? "adelanto" : "cuota";
    if (next === current) return;
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const updated = await updateSaleInstallment(cuotasSale.id, inst.id, { kind: next });
      setCuotasSale(updated);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo cambiar el tipo");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const applyPaidAmount = async (inst, rawAmount) => {
    if (!cuotasSale || !inst) return;
    const amountPaid = Math.round(Number(rawAmount) * 100) / 100;
    if (Number.isNaN(amountPaid) || amountPaid < 0) {
      setDueDateError("Indicá un monto cobrado válido.");
      return;
    }
    if (Math.abs(amountPaid - Number(inst.amount_paid || 0)) < 0.009) {
      setEditingPaidId(null);
      return;
    }
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const updated = await updateSaleInstallment(cuotasSale.id, inst.id, {
        amount_paid: amountPaid,
      });
      setCuotasSale(updated);
      setEditingPaidId(null);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo corregir el cobro");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const applyPaidAt = async (inst, paidAt) => {
    if (!cuotasSale || !inst) return;
    const day = isoDay(paidAt);
    if (!day) {
      setEditingPaidAtId(null);
      return;
    }
    if (isoDay(inst.paid_at) === day) {
      setEditingPaidAtId(null);
      return;
    }
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const updated = await updateSaleInstallment(cuotasSale.id, inst.id, {
        paid_at: day,
      });
      setCuotasSale(updated);
      setEditingPaidAtId(null);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo cambiar la fecha de cobro");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const shiftPlan = async (months) => {
    if (!cuotasSale) return;
    const label =
      months < 0
        ? "Las cuotas pasan un mes atrás. Lo cobrado y la fecha real de pago se mantienen. Los saldos anticipo no se mueven."
        : "Las cuotas pasan un mes adelante. Lo cobrado y la fecha real de pago se mantienen. Los saldos anticipo no se mueven.";
    if (!window.confirm(label)) return;
    setShiftingPlan(true);
    setDueDateError("");
    try {
      const updated = await shiftSaleDueDates(cuotasSale.id, months);
      setCuotasSale(updated);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo correr el plan");
    } finally {
      setShiftingPlan(false);
    }
  };

  const removeCuota = async (inst) => {
    if (!cuotasSale || !inst) return;
    if (!window.confirm("¿Borrar esta cuota del plan?")) return;
    setDueDateSavingId(inst.id);
    setDueDateError("");
    try {
      const updated = await deleteSaleInstallment(cuotasSale.id, inst.id);
      setCuotasSale(updated);
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo borrar la cuota");
    } finally {
      setDueDateSavingId(null);
    }
  };

  const submitNewCuota = async (e) => {
    e.preventDefault();
    if (!cuotasSale) return;
    const amount = Math.round(Number(newCuota.amount) * 100) / 100;
    if (!newCuota.due_date || !amount || amount <= 0) {
      setDueDateError("Indicá fecha y monto de la cuota nueva.");
      return;
    }
    setAddingCuota(true);
    setDueDateError("");
    try {
      const updated = await addSaleInstallment(cuotasSale.id, {
        due_date: newCuota.due_date,
        amount,
        kind: newCuota.kind || "cuota",
      });
      setCuotasSale(updated);
      setNewCuota({ due_date: todayISO(), amount: "", kind: "cuota" });
      await load();
    } catch (err) {
      setDueDateError(err.message || "No se pudo agregar la cuota");
    } finally {
      setAddingCuota(false);
    }
  };

  const moveCuotaToEnd = (inst) => {
    applyDueDate(inst, null, { move_to_end: true });
  };

  const exportReport = async () => {
    try {
      setExporting(true);
      setError("");
      const sales = await fetchAllSales({
        q: debouncedSearch || undefined,
        status: statusFilter || undefined,
        keepManaging: managingFilter || undefined,
        month: dateFilter || undefined,
        collect: collectFilter || undefined,
      });
      downloadSalesReport(sales, {
        subtitle: `Exportado el ${new Date().toLocaleDateString("es-AR")} · ${sales.length} venta${sales.length === 1 ? "" : "s"}`,
      });
    } catch (err) {
      setError(err.message || "No se pudo exportar el reporte");
    } finally {
      setExporting(false);
    }
  };

  const pageItems = [];
  const totalPages = Math.max(pages, 1);
  const windowStart = Math.max(1, page - 2);
  const windowEnd = Math.min(totalPages, windowStart + 4);
  for (let p = windowStart; p <= windowEnd; p += 1) {
    pageItems.push(p);
  }

  return (
    <div>
      <input
        ref={docInput}
        type="file"
        accept="application/pdf,image/jpeg,image/png,image/webp"
        className="d-none"
        onChange={handleDocument}
      />
      <h2 className="h4">Ventas</h2>
      <p className="text-muted small">
        Lo primero que ves son las ventas con cuotas por cobrar. El detalle de cuotas sigue en el modal.
        Si anotaste mal la dirección al vender, podés corregirla acá: las vendidas ya no aparecen en Propiedades.
      </p>
      <div className="mb-3">
        <Button variant="outline-primary" size="sm" onClick={exportReport} disabled={exporting}>
          {exporting ? "Generando..." : "Exportar reporte"}
        </Button>
        <span className="text-muted small ms-2">
          Incluye propiedad, comprador, cuota, pagado, saldo y fecha de fin. Respeta los filtros actuales.
        </span>
      </div>
      {error && (
        <Alert variant="danger" dismissible onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {pendingInstallments > 0 && (
        <Alert variant={overdueInstallments ? "warning" : "info"} className="d-flex flex-wrap align-items-center justify-content-between gap-2">
          <div>
            <strong>
              {pendingInstallments} cuota{pendingInstallments === 1 ? "" : "s"} por cobrar
            </strong>
            {overdueInstallments > 0 && (
              <>
                {" "}
                · {overdueInstallments} vencida{overdueInstallments === 1 ? "" : "s"}
              </>
            )}
            {pendingSales > 0 && (
              <span className="text-muted">
                {" "}
                en {pendingSales} venta{pendingSales === 1 ? "" : "s"}
              </span>
            )}
          </div>
          {collectFilter !== "pending" && (
            <Button
              size="sm"
              variant="outline-dark"
              onClick={() => {
                setCollectFilter("pending");
                setStatusFilter("");
                setDateFilter("");
              }}
            >
              Ver por cobrar
            </Button>
          )}
        </Alert>
      )}
      <Card className="mb-4">
        <Card.Body>
          <Row className="g-3">
            <Col xs={12}>
              <div className="d-flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant={collectFilter === "pending" ? "warning" : "outline-warning"}
                  onClick={() => {
                    setCollectFilter("pending");
                    setStatusFilter("");
                  }}
                >
                  Por cobrar
                  {pendingInstallments > 0 ? ` (${pendingInstallments})` : ""}
                </Button>
                <Button
                  size="sm"
                  variant={collectFilter === "overdue" ? "danger" : "outline-danger"}
                  onClick={() => {
                    setCollectFilter("overdue");
                    setStatusFilter("");
                  }}
                >
                  Vencidas
                  {overdueInstallments > 0 ? ` (${overdueInstallments})` : ""}
                </Button>
                <Button
                  size="sm"
                  variant={collectFilter === "" ? "secondary" : "outline-secondary"}
                  onClick={() => setCollectFilter("")}
                >
                  Todas las ventas
                </Button>
              </div>
            </Col>
            <Col xs={12} md={4}>
              <InputGroup>
                <InputGroup.Text>
                  <Search />
                </InputGroup.Text>
                <Form.Control
                  placeholder="Buscar por comprador, propiedad o cochera..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                />
              </InputGroup>
            </Col>
            <Col xs={12} md={4}>
              <InputGroup>
                <Button
                  variant="outline-secondary"
                  onClick={() => setDateFilter((v) => shiftMonth(v || currentMonthValue(), -1))}
                >
                  ‹
                </Button>
                <InputGroup.Text>
                  <Calendar />
                </InputGroup.Text>
                <Form.Control
                  type="month"
                  value={dateFilter}
                  onChange={(e) => setDateFilter(e.target.value)}
                />
                <Button
                  variant="outline-secondary"
                  onClick={() => setDateFilter((v) => shiftMonth(v || currentMonthValue(), 1))}
                >
                  ›
                </Button>
              </InputGroup>
              <Form.Text className="text-muted">
                Mes de la venta o del vencimiento de una cuota.
              </Form.Text>
              {dateFilter && (
                <Button
                  variant="link"
                  size="sm"
                  className="p-0 ms-2"
                  onClick={() => setDateFilter("")}
                >
                  Ver todas
                </Button>
              )}
            </Col>
            <Col xs={12} md={2}>
              <Form.Select
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  if (e.target.value) setCollectFilter("");
                }}
                aria-label="Filtrar estado"
              >
                <option value="">Todos los estados</option>
                <option value="PAGADA">Pagada</option>
                <option value="PARCIAL">Parcial</option>
                <option value="PENDIENTE">Pendiente</option>
              </Form.Select>
            </Col>
            <Col xs={12} md={2}>
              <Form.Select
                value={managingFilter}
                onChange={(e) => setManagingFilter(e.target.value)}
                aria-label="Filtrar administración"
              >
                <option value="">Toda la cartera</option>
                <option value="yes">Sigo administrando</option>
                <option value="no">Fuera de cartera</option>
              </Form.Select>
            </Col>
          </Row>
        </Card.Body>
      </Card>
      {loading ? (
        <Spinner animation="border" />
      ) : (
        <>
          <div className="table-responsive">
            <Table striped bordered hover>
              <thead>
                <tr>
                  <th>Fecha</th>
                  <th>Propiedad</th>
                  <th>Comprador</th>
                  <th>Moneda</th>
                  <th>Total</th>
                  <th>Pagado</th>
                  <th>Saldo</th>
                  <th>Estado</th>
                  <th>Administración</th>
                  <th>Cuotas</th>
                </tr>
              </thead>
              <tbody>
                {items.map((sale) => {
                  const nextInst = nextPendingInstallment(sale);
                  const overdue = isOverdue(nextInst);
                  return (
                  <tr key={sale.id}>
                    <td>{formatDueDay(sale.sale_date)}</td>
                    <td>
                      {sale.garage_id && (
                        <Badge bg="secondary" className="me-1">Cochera</Badge>
                      )}
                      {sale.property_direction}
                    </td>
                    <td>
                      {sale.buyer_name || "—"}
                      <BuyerContactLinks sale={sale} />
                      <div className="mt-1">
                        <button
                          type="button"
                          className="btn p-0 border-0 bg-transparent text-secondary"
                          style={{ fontSize: "0.72rem", lineHeight: 1.2 }}
                          onClick={() => openContactEdit(sale)}
                        >
                          <Pencil size={11} className="me-1" />
                          {sale.buyer_phone || sale.buyer_email ? "Editar contacto" : "Agregar contacto"}
                        </button>
                      </div>
                    </td>
                    <td>{isDollars(sale.currency) ? "Dólares" : "Pesos"}</td>
                    <td>{money(sale.total_amount, sale.currency)}</td>
                    <td>{money(sale.amount_paid, sale.currency)}</td>
                    <td>{Number(sale.remaining) <= 0.009 ? "—" : money(sale.remaining, sale.currency)}</td>
                    <td>{statusBadge(sale.status)}</td>
                    <td>
                      {sale.keep_managing ? (
                        <Badge bg="info">Sigo administrando</Badge>
                      ) : (
                        <Badge bg="dark">Fuera de cartera</Badge>
                      )}
                      {!sale.garage_id && (
                        <div className="mt-1">
                          <button
                            type="button"
                            className="btn p-0 border-0 bg-transparent text-secondary"
                            style={{ fontSize: "0.72rem", lineHeight: 1.2 }}
                            onClick={() => openAddressEdit(sale)}
                          >
                            <Pencil size={11} className="me-1" />
                            Corregir dirección
                          </button>
                        </div>
                      )}
                    </td>
                    <td>
                      {nextInst ? (
                        <div className="mb-2">
                          <div className="fw-semibold">
                            Cobrar {money(nextInst.remaining, sale.currency)}{" "}
                            {kindBadge(nextInst)}
                          </div>
                          <div className="small text-muted">
                            Vence {formatDueDay(nextInst.due_date)}
                            {overdue && (
                              <>
                                {" "}
                                <Badge bg="danger">Vencida</Badge>
                              </>
                            )}
                          </div>
                          <Button
                            size="sm"
                            variant={overdue ? "danger" : "success"}
                            className="mt-1 me-2"
                            onClick={() => openPay(sale, nextInst)}
                          >
                            Cobrar
                          </Button>
                        </div>
                      ) : (
                        <div className="small text-muted mb-1">{installmentSummary(sale)}</div>
                      )}
                      <div className="d-flex flex-wrap gap-1">
                        <Button
                          size="sm"
                          variant="outline-primary"
                          onClick={async () => {
                            setPayTarget(null);
                            setDueDateError("");
                            setCuotasSale(sale);
                            try {
                              const full = await getSale(sale.id);
                              setCuotasSale(full);
                            } catch (err) {
                              setDueDateError(
                                err.message || "No se pudieron cargar los pagos de las cuotas."
                              );
                            }
                          }}
                        >
                          Ver cuotas
                        </Button>
                        {sale.document_path && (
                          <Button
                            size="sm"
                            variant="outline-secondary"
                            as="a"
                            href={mediaUrl(sale.document_path)}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Ver contrato
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="outline-secondary"
                          disabled={uploadingSaleId === sale.id}
                          onClick={() => pickDocument(sale)}
                        >
                          {uploadingSaleId === sale.id
                            ? "Subiendo..."
                            : sale.document_path
                            ? "Reemplazar contrato"
                            : "Adjuntar contrato"}
                        </Button>
                      </div>
                    </td>
                  </tr>
                  );
                })}
                {!items.length && (
                  <tr>
                    <td colSpan={10} className="text-center text-muted">
                      No hay ventas para este filtro.
                      {collectFilter === "pending"
                        ? " No hay cuotas pendientes de cobro."
                        : collectFilter === "overdue"
                        ? " No hay cuotas vencidas."
                        : ""}
                    </td>
                  </tr>
                )}
              </tbody>
            </Table>
          </div>
          <div className="d-flex flex-column flex-sm-row justify-content-between align-items-sm-center gap-2">
            <small className="text-muted">
              {total} venta{total === 1 ? "" : "s"}
              {pages > 0 ? ` · página ${page} de ${totalPages}` : ""}
            </small>
            <Pagination className="mb-0">
              <Pagination.Prev
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              />
              {pageItems.map((p) => (
                <Pagination.Item key={p} active={p === page} onClick={() => setPage(p)}>
                  {p}
                </Pagination.Item>
              ))}
              <Pagination.Next
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              />
            </Pagination>
          </div>
        </>
      )}

      <Modal
        show={!!cuotasSale}
        onHide={() => {
          setCuotasSale(null);
          setPayTarget(null);
          setDueDateError("");
          setEditingDueId(null);
          setEditingAmountId(null);
          setEditingPaidId(null);
          setEditingPaidAtId(null);
        }}
        size="lg"
        centered
      >
        <Modal.Header closeButton>
          <Modal.Title>Cuotas — {cuotasSale?.property_direction}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          {cuotasSale && (
            <>
              <p className="small text-muted mb-2">
                Comprador: {cuotasSale.buyer_name || "—"}
                {cuotasSale.buyer_phone ? ` · Tel. ${cuotasSale.buyer_phone}` : ""}
                {cuotasSale.buyer_email ? ` · ${cuotasSale.buyer_email}` : ""} · Total{" "}
                {money(cuotasSale.total_amount, cuotasSale.currency)} · {statusBadge(cuotasSale.status)}
                <br />
                Podés corregir vencimiento, monto y lo cobrado. El total de la venta se actualiza con la suma de las cuotas.
              </p>
              <div className="d-flex flex-wrap gap-2 mb-3">
                <Button
                  size="sm"
                  variant="outline-secondary"
                  disabled={shiftingPlan || !!dueDateSavingId}
                  onClick={() => shiftPlan(-1)}
                >
                  {shiftingPlan ? "Corriendo..." : "Mes atrás"}
                </Button>
                <Button
                  size="sm"
                  variant="outline-secondary"
                  disabled={shiftingPlan || !!dueDateSavingId}
                  onClick={() => shiftPlan(1)}
                >
                  Mes adelante
                </Button>
                <span className="small text-muted align-self-center">
                  Corre el plan un mes. Los saldos anticipo no se mueven.
                </span>
              </div>
              {dueDateError && (
                <Alert variant="danger" className="py-2" dismissible onClose={() => setDueDateError("")}>
                  {dueDateError}
                </Alert>
              )}
              <Table striped bordered hover size="sm" className="mb-3">
                <thead>
                  <tr>
                    <th>Tipo</th>
                    <th>Vencimiento</th>
                    <th>Monto</th>
                    <th>Pagado</th>
                    <th>Saldo</th>
                    <th>Estado</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(cuotasSale.installments || []).map((inst) => {
                    const pending = Number(inst.remaining) > 0.009;
                    const overdue = pending && isOverdue(inst);
                    const adelanto = isAdvance(inst);
                    const savingDue = dueDateSavingId === inst.id;
                    const lastCuota = isLastCuota(cuotasSale, inst);
                    const editing = editingDueId === inst.id;
                    const editingAmount = editingAmountId === inst.id;
                    const editingPaid = editingPaidId === inst.id;
                    const editingPaidAt = editingPaidAtId === inst.id;
                    const canDelete =
                      Number(inst.amount_paid || 0) <= 0.009 &&
                      (cuotasSale.installments || []).length > 1;
                    const canResetPayment = !adelanto && !pending;
                    return (
                      <tr key={inst.id} className={overdue ? "table-danger" : ""}>
                        <td style={{ minWidth: 140 }}>
                          <Form.Select
                            size="sm"
                            value={adelanto ? "adelanto" : "cuota"}
                            disabled={!!dueDateSavingId}
                            onChange={(e) => applyKind(inst, e.target.value)}
                            aria-label="Tipo de ítem"
                          >
                            <option value="cuota">Cuota</option>
                            <option value="adelanto">Saldo anticipo</option>
                          </Form.Select>
                        </td>
                        <td>
                          {editing ? (
                            <Form.Control
                              type="date"
                              size="sm"
                              autoFocus
                              defaultValue={isoDay(inst.due_date)}
                              disabled={!!dueDateSavingId}
                              onBlur={(e) => applyDueDate(inst, e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  e.preventDefault();
                                  applyDueDate(inst, e.target.value);
                                }
                                if (e.key === "Escape") setEditingDueId(null);
                              }}
                            />
                          ) : (
                            <div className="d-flex align-items-center gap-1">
                              <span>{formatDueDay(inst.due_date)}</span>
                              <Button
                                size="sm"
                                variant="link"
                                className="p-0 text-secondary"
                                style={{ lineHeight: 1 }}
                                disabled={!!dueDateSavingId}
                                title="Cambiar vencimiento"
                                onClick={() => {
                                  setEditingAmountId(null);
                                  setEditingPaidId(null);
                                  setEditingPaidAtId(null);
                                  setEditingDueId(inst.id);
                                }}
                              >
                                <Pencil size={12} />
                              </Button>
                            </div>
                          )}
                          {!adelanto && !lastCuota && (
                            <Button
                              size="sm"
                              variant="link"
                              className="p-0 mt-1 text-secondary"
                              style={{ fontSize: "0.75rem", textDecoration: "none" }}
                              disabled={!!dueDateSavingId}
                              onClick={() => moveCuotaToEnd(inst)}
                            >
                              {savingDue ? "Guardando..." : "Pasar al final"}
                            </Button>
                          )}
                          {canResetPayment && (
                            <Button
                              size="sm"
                              variant="link"
                              className="p-0 mt-1 text-secondary d-block"
                              style={{ fontSize: "0.75rem", textDecoration: "none" }}
                              disabled={!!dueDateSavingId}
                              onClick={() => applyDueDate(inst, null, { reset_payment: true })}
                            >
                              {savingDue ? "Guardando..." : "Dejar pendiente"}
                            </Button>
                          )}
                        </td>
                        <td>
                          {editingAmount ? (
                            <Form.Control
                              type="number"
                              size="sm"
                              min="0.01"
                              step="0.01"
                              autoFocus
                              defaultValue={Number(inst.amount || 0)}
                              disabled={!!dueDateSavingId}
                              onBlur={(e) => applyAmount(inst, e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  e.preventDefault();
                                  applyAmount(inst, e.target.value);
                                }
                                if (e.key === "Escape") setEditingAmountId(null);
                              }}
                            />
                          ) : (
                            <div className="d-flex align-items-center gap-1">
                              <span>{money(inst.amount, cuotasSale.currency)}</span>
                              <Button
                                size="sm"
                                variant="link"
                                className="p-0 text-secondary"
                                style={{ lineHeight: 1 }}
                                disabled={!!dueDateSavingId}
                                title="Cambiar monto"
                                onClick={() => {
                                  setEditingDueId(null);
                                  setEditingPaidId(null);
                                  setEditingPaidAtId(null);
                                  setEditingAmountId(inst.id);
                                }}
                              >
                                <Pencil size={12} />
                              </Button>
                            </div>
                          )}
                        </td>
                        <td>
                          {editingPaid ? (
                            <Form.Control
                              type="number"
                              size="sm"
                              min="0"
                              step="0.01"
                              autoFocus
                              defaultValue={Number(inst.amount_paid || 0)}
                              disabled={!!dueDateSavingId}
                              onBlur={(e) => applyPaidAmount(inst, e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  e.preventDefault();
                                  applyPaidAmount(inst, e.target.value);
                                }
                                if (e.key === "Escape") setEditingPaidId(null);
                              }}
                            />
                          ) : (
                            <div className="d-flex align-items-center gap-1">
                              <span>{money(inst.amount_paid, cuotasSale.currency)}</span>
                              <Button
                                size="sm"
                                variant="link"
                                className="p-0 text-secondary"
                                style={{ lineHeight: 1 }}
                                disabled={!!dueDateSavingId}
                                title="Corregir cobro"
                                onClick={() => {
                                  setEditingDueId(null);
                                  setEditingAmountId(null);
                                  setEditingPaidAtId(null);
                                  setEditingPaidId(inst.id);
                                }}
                              >
                                <Pencil size={12} />
                              </Button>
                            </div>
                          )}
                          {Number(inst.amount_paid) > 0 && (
                            editingPaidAt ? (
                              <Form.Control
                                type="date"
                                size="sm"
                                className="mt-1"
                                autoFocus
                                defaultValue={isoDay(inst.paid_at) || todayISO()}
                                disabled={!!dueDateSavingId}
                                onBlur={(e) => applyPaidAt(inst, e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    applyPaidAt(inst, e.target.value);
                                  }
                                  if (e.key === "Escape") setEditingPaidAtId(null);
                                }}
                              />
                            ) : (
                              <small className="text-muted d-block">
                                {inst.paid_at
                                  ? <>Pagado el {formatDueDay(inst.paid_at)}</>
                                  : "Sin fecha de cobro"}
                                {" "}
                                <Button
                                  size="sm"
                                  variant="link"
                                  className="p-0 text-secondary"
                                  style={{ lineHeight: 1, fontSize: "0.75rem" }}
                                  disabled={!!dueDateSavingId}
                                  title="Cambiar fecha de cobro"
                                  onClick={() => {
                                    setEditingDueId(null);
                                    setEditingAmountId(null);
                                    setEditingPaidId(null);
                                    setEditingPaidAtId(inst.id);
                                  }}
                                >
                                  <Pencil size={11} />
                                </Button>
                              </small>
                            )
                          )}
                        </td>
                        <td>{pending ? money(inst.remaining, cuotasSale.currency) : "—"}</td>
                        <td>
                          {!pending ? (
                            <Badge bg="success">Cobrada</Badge>
                          ) : overdue ? (
                            <Badge bg="danger">Vencida</Badge>
                          ) : (
                            <Badge bg="warning" text="dark">Pendiente</Badge>
                          )}
                        </td>
                        <td>
                          <div className="d-flex flex-column gap-1">
                            {pending ? (
                              <Button
                                size="sm"
                                variant={overdue ? "danger" : "success"}
                                onClick={() => openPay(cuotasSale, inst)}
                              >
                                Cobrar
                              </Button>
                            ) : (
                              (() => {
                                const rawPayments = inst.payments || [];
                                const payments = rawPayments.filter(
                                  (row) =>
                                    Number(row.amount) > 0.009 && !isSaleAdelantoFragment(row)
                                );
                                const onlyAdelantoFragments =
                                  rawPayments.length > 0 &&
                                  payments.length === 0 &&
                                  rawPayments.some(isSaleAdelantoFragment);
                                const rows =
                                  payments.length > 0
                                    ? payments
                                    : !onlyAdelantoFragments && Number(inst.amount_paid) > 0.009
                                    ? [
                                        {
                                          id: `fallback-${inst.id}`,
                                          amount: inst.amount_paid,
                                          date: inst.paid_at,
                                          notes: inst.notes,
                                        },
                                      ]
                                    : [];
                                return rows.map((payment, idx) => {
                                  const dates = saleReceiptDates(cuotasSale, inst);
                                  // Un solo cobro en la cuota → el recibo es exactamente "Pagado".
                                  // Varios cobros → cada comprobante usa el monto de ese pago.
                                  const receiptAmount =
                                    rows.length === 1
                                      ? Number(inst.amount_paid || payment.amount || 0)
                                      : Number(payment.amount || 0);
                                  const fields = salePaymentReceiptFields(
                                    cuotasSale,
                                    inst,
                                    payment,
                                    { amount: receiptAmount }
                                  );
                                  return (
                                    <Button
                                      key={payment.id || idx}
                                      size="sm"
                                      variant="outline-secondary"
                                      onClick={() => {
                                        try {
                                          openCashReceiptPrint({
                                            payerName: cuotasSale.buyer_name,
                                            amount: fields.amount,
                                            currency: cuotasSale.currency,
                                            concept: fields.concept,
                                            floor: cuotasSale.property_floor,
                                            apartment: cuotasSale.property_apartment,
                                            direction:
                                              cuotasSale.property_address ||
                                              cuotasSale.property_direction,
                                            garageLabel: saleGarageLabel(cuotasSale),
                                            periodDate: dates.periodDate,
                                            issuedAt: fields.issuedAt || dates.issuedAt,
                                          });
                                        } catch (err) {
                                          window.alert(
                                            err.message || "No se pudo generar el comprobante."
                                          );
                                        }
                                      }}
                                    >
                                      {rows.length > 1
                                        ? `Comprobante ${idx + 1} (${money(
                                            fields.amount,
                                            cuotasSale.currency
                                          )})`
                                        : `Generar comprobante (${money(
                                            fields.amount,
                                            cuotasSale.currency
                                          )})`}
                                    </Button>
                                  );
                                });
                              })()
                            )}
                            {canDelete && (
                              <Button
                                size="sm"
                                variant="outline-danger"
                                disabled={!!dueDateSavingId}
                                onClick={() => removeCuota(inst)}
                              >
                                Borrar
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
              <Form onSubmit={submitNewCuota} className="border rounded p-3">
                <div className="fw-semibold mb-2">Agregar cuota</div>
                <Row className="g-2 align-items-end">
                  <Col md={3}>
                    <Form.Label className="small mb-1">Tipo</Form.Label>
                    <Form.Select
                      size="sm"
                      value={newCuota.kind}
                      onChange={(e) => setNewCuota({ ...newCuota, kind: e.target.value })}
                    >
                      <option value="cuota">Cuota</option>
                      <option value="adelanto">Saldo anticipo</option>
                    </Form.Select>
                  </Col>
                  <Col md={3}>
                    <Form.Label className="small mb-1">Vencimiento</Form.Label>
                    <Form.Control
                      type="date"
                      size="sm"
                      value={newCuota.due_date}
                      onChange={(e) => setNewCuota({ ...newCuota, due_date: e.target.value })}
                      required
                    />
                  </Col>
                  <Col md={3}>
                    <Form.Label className="small mb-1">Monto</Form.Label>
                    <Form.Control
                      type="number"
                      size="sm"
                      min="0.01"
                      step="0.01"
                      value={newCuota.amount}
                      onChange={(e) => setNewCuota({ ...newCuota, amount: e.target.value })}
                      required
                    />
                  </Col>
                  <Col md={3}>
                    <Button type="submit" size="sm" variant="primary" disabled={addingCuota}>
                      {addingCuota ? "Agregando..." : "Agregar"}
                    </Button>
                  </Col>
                </Row>
              </Form>
            </>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button
            variant="secondary"
            onClick={() => {
              setCuotasSale(null);
              setPayTarget(null);
              setEditingDueId(null);
              setEditingAmountId(null);
            }}
          >
            Cerrar
          </Button>
        </Modal.Footer>
      </Modal>

      <Modal show={!!payTarget && !overpayOpen} onHide={() => setPayTarget(null)} centered>
        <Form onSubmit={submitPay}>
          <Modal.Header closeButton>
            <Modal.Title>
              {payTarget && isAdvance(payTarget.inst) ? "Cobrar saldo anticipo" : "Cobrar cuota"}
            </Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <p className="small text-muted">
              {payTarget?.sale?.property_direction} ·{" "}
              {payTarget && isAdvance(payTarget.inst) ? "saldo anticipo" : "cuota"} · saldo{" "}
              {money(payTarget?.inst?.remaining, payTarget?.sale?.currency)}
            </p>
            <Form.Group className="mb-3">
              <Form.Label>Fecha de pago</Form.Label>
              <Form.Control
                type="date"
                value={payForm.paid_at}
                onChange={(e) => setPayForm({ ...payForm, paid_at: e.target.value })}
                required
              />
              <Form.Text className="text-muted">
                El día en que pagaron, aunque el comprobante llegue después.
              </Form.Text>
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Label>Monto</Form.Label>
              <Form.Control
                type="number"
                min="0.01"
                step="0.01"
                value={payForm.amount}
                onChange={(e) => setPayForm({ ...payForm, amount: e.target.value })}
                required
              />
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Label>Método</Form.Label>
              <Form.Select
                value={payForm.method}
                onChange={(e) => setPayForm({ ...payForm, method: e.target.value })}
              >
                <option value="transferencia">Transferencia</option>
                <option value="efectivo">Efectivo</option>
                <option value="cheque">Cheque</option>
              </Form.Select>
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Label>¿Quién cobró?</Form.Label>
              <Form.Select
                value={payForm.received_by}
                onChange={(e) => setPayForm({ ...payForm, received_by: e.target.value })}
              >
                <option value="DUENO">El dueño vendedor</option>
                <option value="INTERMEDIARIO">Yo / intermediario</option>
              </Form.Select>
            </Form.Group>
            <Form.Group>
              <Form.Label>Nota</Form.Label>
              <Form.Control
                value={payForm.notes}
                onChange={(e) => setPayForm({ ...payForm, notes: e.target.value })}
              />
            </Form.Group>
          </Modal.Body>
          <Modal.Footer>
            <Button variant="secondary" onClick={() => setPayTarget(null)} disabled={saving}>
              Cancelar
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? "Guardando..." : "Cobrar"}
            </Button>
          </Modal.Footer>
        </Form>
      </Modal>

      <Modal show={overpayOpen} onHide={() => setOverpayOpen(false)} centered>
        <Modal.Header closeButton>
          <Modal.Title>Se está pagando de más</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Alert variant="warning" className="small">
            Saldo de la cuota: {money(payTarget?.inst?.remaining, payTarget?.sale?.currency)}
            <br />
            Monto cargado: {money(payForm.amount, payTarget?.sale?.currency)}
            <br />
            Excedente: <strong>{money(extraPay(), payTarget?.sale?.currency)}</strong>
          </Alert>
          <p className="mb-2">¿Cuál es el motivo?</p>
          {overpayError && <Alert variant="danger" className="py-2">{overpayError}</Alert>}
          <Form.Check
            type="radio"
            id="sale-overpay-adelanto"
            name="saleOverpayReason"
            label="Adelanto: se cubre esta cuota y el resto va a las siguientes"
            checked={overpayReason === "adelanto"}
            onChange={() => setOverpayReason("adelanto")}
            className="mb-2"
          />
          <Form.Check
            type="radio"
            id="sale-overpay-otro"
            name="saleOverpayReason"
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

      <Modal show={!!contactSale} onHide={() => setContactSale(null)} centered>
        <Form onSubmit={submitContact}>
          <Modal.Header closeButton>
            <Modal.Title>Contacto del comprador</Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <p className="small text-muted">
              {contactSale?.buyer_name || "—"} · {contactSale?.property_direction}
            </p>
            {contactError && <Alert variant="danger" className="py-2">{contactError}</Alert>}
            <Form.Group className="mb-3">
              <Form.Label>Teléfono</Form.Label>
              <Form.Control
                type="tel"
                value={contactForm.buyer_phone}
                onChange={(e) => setContactForm({ ...contactForm, buyer_phone: e.target.value })}
                placeholder="341 555-1234"
              />
            </Form.Group>
            <Form.Group>
              <Form.Label>Email</Form.Label>
              <Form.Control
                type="email"
                value={contactForm.buyer_email}
                onChange={(e) => setContactForm({ ...contactForm, buyer_email: e.target.value })}
                placeholder="comprador@mail.com"
              />
            </Form.Group>
          </Modal.Body>
          <Modal.Footer>
            <Button variant="secondary" onClick={() => setContactSale(null)} disabled={contactSaving}>
              Cancelar
            </Button>
            <Button type="submit" variant="primary" disabled={contactSaving}>
              {contactSaving ? "Guardando..." : "Guardar"}
            </Button>
          </Modal.Footer>
        </Form>
      </Modal>

      <Modal
        show={!!addressSale}
        onHide={() => !addressSaving && setAddressSale(null)}
        centered
      >
        <Form onSubmit={submitAddress}>
          <Modal.Header closeButton>
            <Modal.Title>Corregir dirección</Modal.Title>
          </Modal.Header>
          <Modal.Body>
            <p className="small text-muted">
              Esto actualiza la propiedad vendida. Ventas, caja y los próximos recibos van a mostrar la dirección nueva.
            </p>
            {addressError && <Alert variant="danger">{addressError}</Alert>}
            <Form.Group className="mb-3">
              <Form.Label>Dirección</Form.Label>
              <Form.Control
                value={addressForm.direction}
                onChange={(e) =>
                  setAddressForm((prev) => ({ ...prev, direction: e.target.value }))
                }
                placeholder="Calle y número"
                autoFocus
                required
              />
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Label>Piso</Form.Label>
              <Form.Control
                value={addressForm.floor}
                onChange={(e) =>
                  setAddressForm((prev) => ({ ...prev, floor: e.target.value }))
                }
                placeholder="Opcional"
              />
            </Form.Group>
            <Form.Group>
              <Form.Label>Departamento</Form.Label>
              <Form.Control
                value={addressForm.apartment}
                onChange={(e) =>
                  setAddressForm((prev) => ({ ...prev, apartment: e.target.value }))
                }
                placeholder="Opcional"
              />
            </Form.Group>
          </Modal.Body>
          <Modal.Footer>
            <Button
              variant="outline-secondary"
              onClick={() => setAddressSale(null)}
              disabled={addressSaving}
            >
              Cancelar
            </Button>
            <Button type="submit" variant="primary" disabled={addressSaving}>
              {addressSaving ? "Guardando..." : "Guardar"}
            </Button>
          </Modal.Footer>
        </Form>
      </Modal>
      <FeedbackModal
        show={!!feedback}
        variant={feedback?.variant}
        title={feedback?.title}
        message={feedback?.message}
        onGenerateReceipt={
          feedback?.receipt
            ? () => {
                const { sale, inst, amount, cuotaAmount, advanceAmount, paidAt } =
                  feedback.receipt;
                const dates = saleReceiptDates(sale, inst);
                const fields = salePaymentReceiptFields(
                  sale,
                  inst,
                  { amount, date: paidAt, notes: inst?.notes },
                  { amount }
                );
                openCashReceiptPrint({
                    payerName: sale.buyer_name,
                    amount: fields.amount,
                    currency: sale.currency,
                    concept: fields.concept,
                    floor: sale.property_floor,
                    apartment: sale.property_apartment,
                    direction: sale.property_address || sale.property_direction,
                    garageLabel: saleGarageLabel(sale),
                    periodDate: dates.periodDate,
                    issuedAt: fields.issuedAt || dates.issuedAt,
                  });
              }
            : undefined
        }
        onClose={() => setFeedback(null)}
      />
    </div>
  );
}
