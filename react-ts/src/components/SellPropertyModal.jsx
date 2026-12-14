import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Form, Modal, Row, Col, Spinner } from "react-bootstrap";
import { getOwners, createOwner } from "../api/person";
import { sellProperty } from "../api/sale";
import { sellGarage } from "../api/garage";

function todayISO() {
  const t = new Date();
  const m = String(t.getMonth() + 1).padStart(2, "0");
  const d = String(t.getDate()).padStart(2, "0");
  return `${t.getFullYear()}-${m}-${d}`;
}

function addMonthsISO(iso, months) {
  const [y, m, d] = String(iso || todayISO())
    .slice(0, 10)
    .split("-")
    .map(Number);
  const date = new Date(y, m - 1 + months, d);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(
    date.getDate()
  ).padStart(2, "0")}`;
}

function round2(n) {
  return Math.round(Number(n || 0) * 100) / 100;
}

function newBlock(type = "serie") {
  if (type === "adelanto") {
    return {
      id: `${Date.now()}-${Math.random()}`,
      type: "adelanto",
      amount: "",
      due_date: todayISO(),
      paid: true,
    };
  }
  if (type === "puntual") {
    return {
      id: `${Date.now()}-${Math.random()}`,
      type: "puntual",
      amount: "",
      due_date: todayISO(),
      paid: false,
    };
  }
  return {
    id: `${Date.now()}-${Math.random()}`,
    type: "serie",
    amount: "",
    count: "12",
    first_due: todayISO(),
  };
}

export default function SellPropertyModal({ show, onHide, property, garage, onSold }) {
  const targetLabel = garage
    ? garage.label || `Garage N° ${garage.number}`
    : property?.direction;
  const currentOwner = garage ? garage.owner_name : property?.owner?.name;
  const [owners, setOwners] = useState([]);
  const [keepManaging, setKeepManaging] = useState(true);
  const [buyerOwnerId, setBuyerOwnerId] = useState("");
  const [buyerName, setBuyerName] = useState("");
  const [buyerPhone, setBuyerPhone] = useState("");
  const [buyerEmail, setBuyerEmail] = useState("");
  const [newBuyer, setNewBuyer] = useState({ name: "", phone: "", email: "" });
  const [creatingBuyer, setCreatingBuyer] = useState(false);
  const [saleDate, setSaleDate] = useState(todayISO());
  const [currency, setCurrency] = useState("PESOS");
  const [totalAmount, setTotalAmount] = useState("");
  const [mode, setMode] = useState("contado");
  const [paidNow, setPaidNow] = useState(true);
  const [blocks, setBlocks] = useState([newBlock("adelanto"), newBlock("serie")]);
  const [installments, setInstallments] = useState([]);
  const [method, setMethod] = useState("transferencia");
  const [receivedBy, setReceivedBy] = useState("DUENO");
  const [notes, setNotes] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!show) return;
    setKeepManaging(true);
    setBuyerOwnerId("");
    setBuyerName("");
    setBuyerPhone("");
    setBuyerEmail("");
    setNewBuyer({ name: "", phone: "", email: "" });
    setCreatingBuyer(false);
    setSaleDate(todayISO());
    setCurrency("PESOS");
    setTotalAmount("");
    setMode("contado");
    setPaidNow(true);
    setBlocks([newBlock("adelanto"), newBlock("serie")]);
    setInstallments([]);
    setMethod("transferencia");
    setReceivedBy("DUENO");
    setNotes("");
    setError("");
    setSaving(false);
    getOwners()
      .then((list) => setOwners(list || []))
      .catch(() => setOwners([]));
  }, [show, property?.id, garage?.id]);

  const installmentSum = useMemo(
    () => round2(installments.reduce((acc, row) => acc + (Number(row.amount) || 0), 0)),
    [installments]
  );
  const total = round2(totalAmount);
  const blocksSum = useMemo(
    () =>
      round2(
        blocks.reduce((acc, block) => {
          if (block.type === "serie") {
            return acc + round2(Number(block.amount) || 0) * Math.max(0, Number(block.count) || 0);
          }
          return acc + round2(Number(block.amount) || 0);
        }, 0)
      ),
    [blocks]
  );

  const handleCreateBuyer = async () => {
    if (!newBuyer.name.trim()) {
      setError("El comprador necesita un nombre.");
      return;
    }
    setCreatingBuyer(true);
    setError("");
    try {
      const created = await createOwner({
        name: newBuyer.name.trim(),
        phone: newBuyer.phone || "",
        email: newBuyer.email || "",
      });
      setOwners((prev) => [...prev, created]);
      setBuyerOwnerId(String(created.id));
      setBuyerPhone(newBuyer.phone || "");
      setBuyerEmail(newBuyer.email || "");
      setNewBuyer({ name: "", phone: "", email: "" });
    } catch (err) {
      setError(err.message || "No se pudo crear el dueño.");
    } finally {
      setCreatingBuyer(false);
    }
  };

  const updateBlock = (id, patch) => {
    setBlocks((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)));
  };

  const removeBlock = (id) => {
    setBlocks((prev) => (prev.length <= 1 ? prev : prev.filter((row) => row.id !== id)));
  };

  const generatePlan = () => {
    if (total <= 0) {
      setError("Indicá el monto total de la venta.");
      return;
    }
    const rows = [];
    for (const block of blocks) {
      if (block.type === "serie") {
        const each = round2(block.amount);
        const count = Math.max(0, Math.floor(Number(block.count) || 0));
        if (each <= 0 || count <= 0 || !block.first_due) continue;
        for (let i = 0; i < count; i += 1) {
          rows.push({
            due_date: addMonthsISO(block.first_due, i),
            amount: String(each),
            paid: false,
            kind: "cuota",
          });
        }
        continue;
      }
      const amount = round2(block.amount);
      if (amount <= 0 || !block.due_date) continue;
      rows.push({
        due_date: block.due_date,
        amount: String(amount),
        paid: !!block.paid,
        kind: block.type === "adelanto" ? "adelanto" : "cuota",
      });
    }
    if (!rows.length) {
      setError("Completá al menos un bloque del plan.");
      setInstallments([]);
      return;
    }
    const sum = round2(rows.reduce((acc, row) => acc + Number(row.amount), 0));
    if (Math.abs(sum - total) > 0.05) {
      setError(
        `El plan suma ${sum.toLocaleString("es-AR", {
          minimumFractionDigits: 2,
        })} y el total es ${total.toLocaleString("es-AR", { minimumFractionDigits: 2 })}.`
      );
    } else {
      setError("");
    }
    setInstallments(rows);
  };

  const buildInstallments = () => {
    if (mode === "contado") {
      return [
        {
          due_date: saleDate,
          amount: total,
          paid: paidNow,
          kind: "cuota",
        },
      ];
    }
    return installments
      .filter((row) => row.due_date && Number(row.amount) > 0)
      .map((row) => ({
        due_date: row.due_date,
        amount: round2(row.amount),
        paid: !!row.paid,
        kind: row.kind === "adelanto" ? "adelanto" : "cuota",
      }));
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!property?.id && !garage?.id) return;
    if (!total || total <= 0) {
      setError("Indicá el monto de la venta.");
      return;
    }
    const rows = buildInstallments();
    if (!rows.length) {
      setError(mode === "cuotas" ? "Generá el plan de cuotas antes de guardar." : "Indicá las cuotas.");
      return;
    }
    const sum = round2(rows.reduce((acc, row) => acc + row.amount, 0));
    if (Math.abs(sum - total) > 0.05) {
      setError(`Las cuotas suman ${sum} y el total es ${total}.`);
      return;
    }
    setSaving(true);
    setError("");
    try {
      const sell = garage
        ? (payload) => sellGarage(garage.id, payload)
        : (payload) => sellProperty(property.id, payload);
      const created = await sell({
        keep_managing: keepManaging,
        buyer_owner_id: keepManaging ? Number(buyerOwnerId) : null,
        buyer_name: keepManaging ? undefined : buyerName.trim(),
        buyer_phone: buyerPhone.trim() || null,
        buyer_email: buyerEmail.trim() || null,
        sale_date: saleDate,
        currency,
        total_amount: total,
        notes: notes.trim() || null,
        installments: rows,
        payment_method: method,
        received_by: receivedBy,
      });
      if (onSold) {
        onSold({
          sale: created,
          method,
          paidRows: rows.filter((row) => row.paid),
        });
      }
      onHide();
    } catch (err) {
      setError(err.message || "No se pudo registrar la venta.");
    } finally {
      setSaving(false);
    }
  };

  const moneyLabel = (amount) => {
    const prefix = currency === "DOLARES" ? "U$S" : "$";
    return `${prefix} ${Number(amount || 0).toLocaleString("es-AR", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  };

  return (
    <Modal show={show} onHide={onHide} size="lg" backdrop="static">
      <Form onSubmit={handleSubmit}>
        <Modal.Header closeButton>
          <Modal.Title>{garage ? "Vender cochera" : "Vender propiedad"}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          {error && <Alert variant="danger">{error}</Alert>}
          <p className="text-muted">
            {targetLabel}
            {currentOwner ? ` · Dueño actual: ${currentOwner}` : ""}
          </p>
          <Form.Check
            type="switch"
            id="keep-managing"
            className="mb-3"
            checked={keepManaging}
            onChange={(e) => setKeepManaging(e.target.checked)}
            label="Sigo administrando (el comprador queda como dueño)"
          />
          {keepManaging ? (
            <>
              <Form.Group className="mb-3">
                <Form.Label>Comprador (dueño)</Form.Label>
                <Form.Select
                  value={buyerOwnerId}
                  onChange={(e) => {
                    setBuyerOwnerId(e.target.value);
                    const owner = owners.find((o) => String(o.id) === e.target.value);
                    setBuyerPhone(owner?.phone || "");
                    setBuyerEmail(owner?.email || "");
                  }}
                  required
                >
                  <option value="">Elegí un dueño</option>
                  {owners.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </Form.Select>
                <Form.Text className="text-muted">
                  Si hay contrato vigente, seguís cobrando el alquiler para este dueño. Si está
                  vacía, queda entregada.
                </Form.Text>
              </Form.Group>
              <Alert variant="secondary" className="py-2">
                <div className="fw-semibold mb-2">O crear dueño ahora</div>
                <Row className="g-2">
                  <Col md={4}>
                    <Form.Control
                      placeholder="Nombre"
                      value={newBuyer.name}
                      onChange={(e) => setNewBuyer({ ...newBuyer, name: e.target.value })}
                    />
                  </Col>
                  <Col md={3}>
                    <Form.Control
                      placeholder="Teléfono"
                      value={newBuyer.phone}
                      onChange={(e) => setNewBuyer({ ...newBuyer, phone: e.target.value })}
                    />
                  </Col>
                  <Col md={3}>
                    <Form.Control
                      placeholder="Email"
                      value={newBuyer.email}
                      onChange={(e) => setNewBuyer({ ...newBuyer, email: e.target.value })}
                    />
                  </Col>
                  <Col md={2}>
                    <Button
                      type="button"
                      variant="outline-primary"
                      disabled={creatingBuyer}
                      onClick={handleCreateBuyer}
                    >
                      {creatingBuyer ? <Spinner size="sm" /> : "Alta"}
                    </Button>
                  </Col>
                </Row>
              </Alert>
            </>
          ) : (
            <Form.Group className="mb-3">
              <Form.Label>Nombre del comprador</Form.Label>
              <Form.Control
                value={buyerName}
                onChange={(e) => setBuyerName(e.target.value)}
                required
              />
              <Form.Text className="text-muted">
                Dejás de administrar: se da de baja el contrato si hay, y la propiedad sale de la
                lista activa.
              </Form.Text>
            </Form.Group>
          )}
          <Row>
            <Col md={6}>
              <Form.Group className="mb-3">
                <Form.Label>Teléfono del comprador</Form.Label>
                <Form.Control
                  type="tel"
                  value={buyerPhone}
                  onChange={(e) => setBuyerPhone(e.target.value)}
                  placeholder="341 555-1234"
                />
              </Form.Group>
            </Col>
            <Col md={6}>
              <Form.Group className="mb-3">
                <Form.Label>Email del comprador</Form.Label>
                <Form.Control
                  type="email"
                  value={buyerEmail}
                  onChange={(e) => setBuyerEmail(e.target.value)}
                  placeholder="comprador@mail.com"
                />
              </Form.Group>
            </Col>
          </Row>
          <Row>
            <Col md={4}>
              <Form.Group className="mb-3">
                <Form.Label>Fecha de venta</Form.Label>
                <Form.Control
                  type="date"
                  value={saleDate}
                  onChange={(e) => setSaleDate(e.target.value)}
                  required
                />
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group className="mb-3">
                <Form.Label>Moneda</Form.Label>
                <Form.Select value={currency} onChange={(e) => setCurrency(e.target.value)}>
                  <option value="PESOS">Pesos</option>
                  <option value="DOLARES">Dólares</option>
                </Form.Select>
                <Form.Text className="text-muted">No se mezcla con la otra moneda.</Form.Text>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group className="mb-3">
                <Form.Label>Monto total</Form.Label>
                <Form.Control
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={totalAmount}
                  onChange={(e) => setTotalAmount(e.target.value)}
                  required
                />
              </Form.Group>
            </Col>
          </Row>
          <Form.Group className="mb-3">
            <Form.Label>Forma de cobro</Form.Label>
            <Form.Select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="contado">Contado (un pago)</option>
              <option value="cuotas">Plan de cuotas</option>
            </Form.Select>
          </Form.Group>
          {mode === "contado" ? (
            <Form.Check
              className="mb-3"
              type="checkbox"
              id="paid-now"
              checked={paidNow}
              onChange={(e) => setPaidNow(e.target.checked)}
              label="Ya está cobrado"
            />
          ) : (
            <div className="mb-3">
              <p className="small text-muted">
                Armá el plan por bloques. Ejemplo: contado 25.000, un pago de 5.000 el 15/12 y
                después 15 cuotas de 1.000 desde enero.
              </p>
              {blocks.map((block, index) => (
                <div key={block.id} className="border rounded p-3 mb-2">
                  <div className="d-flex justify-content-between align-items-center mb-2">
                    <Form.Select
                      size="sm"
                      style={{ maxWidth: 220 }}
                      value={block.type}
                      onChange={(e) => {
                        const next = newBlock(e.target.value);
                        next.id = block.id;
                        if (e.target.value === "adelanto") next.paid = true;
                        setBlocks((prev) => prev.map((row) => (row.id === block.id ? next : row)));
                      }}
                    >
                      <option value="adelanto">Contado / saldo anticipo</option>
                      <option value="puntual">Pago puntual</option>
                      <option value="serie">Serie mensual</option>
                    </Form.Select>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline-danger"
                      disabled={blocks.length <= 1}
                      onClick={() => removeBlock(block.id)}
                    >
                      Quitar
                    </Button>
                  </div>
                  {block.type === "serie" ? (
                    <Row className="g-2">
                      <Col md={4}>
                        <Form.Label className="small mb-1">Monto de cada cuota</Form.Label>
                        <Form.Control
                          type="number"
                          min="0.01"
                          step="0.01"
                          value={block.amount}
                          onChange={(e) => updateBlock(block.id, { amount: e.target.value })}
                        />
                      </Col>
                      <Col md={4}>
                        <Form.Label className="small mb-1">Cantidad</Form.Label>
                        <Form.Control
                          type="number"
                          min="1"
                          step="1"
                          value={block.count}
                          onChange={(e) => updateBlock(block.id, { count: e.target.value })}
                        />
                      </Col>
                      <Col md={4}>
                        <Form.Label className="small mb-1">Primera cuota</Form.Label>
                        <Form.Control
                          type="date"
                          value={block.first_due}
                          onChange={(e) => updateBlock(block.id, { first_due: e.target.value })}
                        />
                      </Col>
                    </Row>
                  ) : (
                    <Row className="g-2 align-items-end">
                      <Col md={4}>
                        <Form.Label className="small mb-1">Monto</Form.Label>
                        <Form.Control
                          type="number"
                          min="0.01"
                          step="0.01"
                          value={block.amount}
                          onChange={(e) => updateBlock(block.id, { amount: e.target.value })}
                        />
                      </Col>
                      <Col md={4}>
                        <Form.Label className="small mb-1">Fecha</Form.Label>
                        <Form.Control
                          type="date"
                          value={block.due_date}
                          onChange={(e) => updateBlock(block.id, { due_date: e.target.value })}
                        />
                      </Col>
                      <Col md={4} className="pb-2">
                        <Form.Check
                          type="checkbox"
                          id={`block-paid-${block.id}`}
                          checked={!!block.paid}
                          onChange={(e) => updateBlock(block.id, { paid: e.target.checked })}
                          label="Ya está cobrado"
                        />
                      </Col>
                    </Row>
                  )}
                  <div className="small text-muted mt-2">Bloque {index + 1}</div>
                </div>
              ))}
              <div className="d-flex flex-wrap gap-2 mb-2">
                <Button type="button" size="sm" variant="outline-primary" onClick={() => setBlocks((prev) => [...prev, newBlock("adelanto")])}>
                  + Contado / saldo anticipo
                </Button>
                <Button type="button" size="sm" variant="outline-primary" onClick={() => setBlocks((prev) => [...prev, newBlock("puntual")])}>
                  + Pago puntual
                </Button>
                <Button type="button" size="sm" variant="outline-primary" onClick={() => setBlocks((prev) => [...prev, newBlock("serie")])}>
                  + Serie mensual
                </Button>
                <Button type="button" size="sm" variant="primary" onClick={generatePlan}>
                  Generar plan
                </Button>
              </div>
              <div className="small text-muted mb-2">
                Suma de bloques: {moneyLabel(blocksSum)}
                {total > 0 ? ` · Total venta: ${moneyLabel(total)}` : ""}
                {installments.length
                  ? ` · Plan generado: ${installments.length} ítems · ${moneyLabel(installmentSum)}`
                  : ""}
              </div>
              {installments.map((row, index) => (
                <Row key={`${row.due_date}-${index}`} className="g-2 mb-2">
                  <Col md={3}>
                    <Form.Select
                      size="sm"
                      value={row.kind || "cuota"}
                      onChange={(e) => {
                        const next = [...installments];
                        next[index] = { ...row, kind: e.target.value };
                        setInstallments(next);
                      }}
                    >
                      <option value="cuota">Cuota</option>
                      <option value="adelanto">Saldo anticipo</option>
                    </Form.Select>
                  </Col>
                  <Col md={3}>
                    <Form.Control
                      type="date"
                      size="sm"
                      value={row.due_date}
                      onChange={(e) => {
                        const next = [...installments];
                        next[index] = { ...row, due_date: e.target.value };
                        setInstallments(next);
                      }}
                    />
                  </Col>
                  <Col md={3}>
                    <Form.Control
                      type="number"
                      size="sm"
                      min="0.01"
                      step="0.01"
                      value={row.amount}
                      onChange={(e) => {
                        const next = [...installments];
                        next[index] = { ...row, amount: e.target.value };
                        setInstallments(next);
                      }}
                    />
                  </Col>
                  <Col md={2} className="d-flex align-items-center">
                    <Form.Check
                      type="checkbox"
                      id={`inst-paid-${index}`}
                      checked={!!row.paid}
                      onChange={(e) => {
                        const next = [...installments];
                        next[index] = { ...row, paid: e.target.checked };
                        setInstallments(next);
                      }}
                      label="Cobrada"
                    />
                  </Col>
                  <Col md={1}>
                    <Button
                      type="button"
                      variant="outline-danger"
                      size="sm"
                      onClick={() => setInstallments(installments.filter((_, i) => i !== index))}
                    >
                      x
                    </Button>
                  </Col>
                </Row>
              ))}
            </div>
          )}
          <Row>
            <Col md={6}>
              <Form.Group className="mb-3">
                <Form.Label>Método (si hay cobro ahora)</Form.Label>
                <Form.Select value={method} onChange={(e) => setMethod(e.target.value)}>
                  <option value="transferencia">Transferencia</option>
                  <option value="efectivo">Efectivo</option>
                  <option value="cheque">Cheque</option>
                </Form.Select>
              </Form.Group>
            </Col>
            <Col md={6}>
              <Form.Group className="mb-3">
                <Form.Label>¿Quién cobró?</Form.Label>
                <Form.Select value={receivedBy} onChange={(e) => setReceivedBy(e.target.value)}>
                  <option value="DUENO">El dueño vendedor</option>
                  <option value="INTERMEDIARIO">Yo / intermediario (después se lo paso)</option>
                </Form.Select>
              </Form.Group>
            </Col>
          </Row>
          <Form.Group>
            <Form.Label>Notas</Form.Label>
            <Form.Control
              as="textarea"
              rows={2}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={onHide} disabled={saving}>
            Cancelar
          </Button>
          <Button type="submit" variant="primary" disabled={saving}>
            {saving ? "Guardando..." : "Registrar venta"}
          </Button>
        </Modal.Footer>
      </Form>
    </Modal>
  );
}
