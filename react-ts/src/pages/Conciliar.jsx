import { useState } from "react";
import { Alert, Button, Card, Col, Form, Row, Spinner } from "react-bootstrap";
import { confirmTransferNotice, importTransferFile, submitTransferNotice } from "../api/reconciliation";

function parseMoney(raw) {
  const text = String(raw || "").trim();
  if (!text) return 0;
  if (text.includes(",") && text.includes(".")) {
    return Number(text.replace(/\./g, "").replace(",", "."));
  }
  if (text.includes(",")) return Number(text.replace(",", "."));
  return Number(text);
}

function money(value) {
  return Number(value || 0).toLocaleString("es-AR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

const EMPTY_FORM = {
  amount: "",
  paid_on: "",
  payer_name: "",
  payer_cuit: "",
  reference: "",
  operation_number: "",
  concept: "",
};

function ResultList({ items, onConfirm }) {
  if (!items?.length) return null;
  return (
    <div className="d-grid gap-2 mt-3">
      {items.map((item) => (
        <ResultRow key={item.external_id} item={item} onConfirm={onConfirm} />
      ))}
    </div>
  );
}

function ResultRow({ item, onConfirm }) {
  const [periodId, setPeriodId] = useState(item.suggestions?.[0]?.period_id || "");
  const [busy, setBusy] = useState(false);
  const applied = item.status === "applied";
  const duplicate = item.status === "duplicate";
  return (
    <Card>
      <Card.Body className="py-3">
        <div className="d-flex justify-content-between gap-2">
          <strong>${money(item.amount)}</strong>
          <span className={`badge ${applied ? "bg-success" : duplicate ? "bg-secondary" : "bg-warning text-dark"}`}>
            {applied ? "Cargado" : duplicate ? "Ya estaba" : "Para confirmar"}
          </span>
        </div>
        <div className="small text-muted mt-1">
          {[item.paid_on, item.payer_name, item.payer_cuit && `CUIT ${item.payer_cuit}`, item.reference]
            .filter(Boolean)
            .join(" · ") || "Sin datos de quién pagó"}
        </div>
        {item.concept && <div className="small">{item.concept}</div>}
        <div className="small mt-1">{item.detail}</div>
        {item.status === "review" && item.suggestions?.length > 0 && (
          <div className="d-flex flex-wrap gap-2 align-items-end mt-2">
            <Form.Select
              value={periodId}
              onChange={(e) => setPeriodId(e.target.value)}
              style={{ maxWidth: 420 }}
            >
              {item.suggestions.map((option) => (
                <option key={option.period_id} value={option.period_id}>
                  {option.label} · ${money(option.remaining)}
                </option>
              ))}
            </Form.Select>
            <Button
              size="sm"
              disabled={busy || !periodId}
              onClick={async () => {
                setBusy(true);
                try {
                  await onConfirm(item.external_id, Number(periodId));
                } finally {
                  setBusy(false);
                }
              }}
            >
              {busy ? "Cargando..." : "Cargar este mes"}
            </Button>
          </div>
        )}
      </Card.Body>
    </Card>
  );
}

export default function Conciliar() {
  const [file, setFile] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [showForm, setShowForm] = useState(false);
  const [items, setItems] = useState([]);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [emailConfigured, setEmailConfigured] = useState(true);
  const [busy, setBusy] = useState(false);

  const takeResult = (data) => {
    setEmailConfigured(data?.email_configured !== false);
    setNotice(data?.detail || "");
    setShowForm(Boolean(data?.needs_input));
    setItems(data?.items || []);
  };

  const upload = async (event) => {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      takeResult(await importTransferFile(file));
    } catch (err) {
      setError(err.message || "No se pudo leer el archivo");
    } finally {
      setBusy(false);
    }
  };

  const submitManual = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      takeResult(
        await submitTransferNotice({
          ...form,
          amount: parseMoney(form.amount),
          paid_on: form.paid_on || null,
        })
      );
    } catch (err) {
      setError(err.message || "No se pudo cargar");
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (externalId, periodId) => {
    setError("");
    try {
      const item = await confirmTransferNotice(externalId, periodId);
      setItems((current) => current.map((row) => (row.external_id === externalId ? item : row)));
    } catch (err) {
      setError(err.message || "No se pudo confirmar");
    }
  };

  return (
    <div>
      <h2 className="h4">Conciliar transferencia</h2>
      <p className="text-muted small">
        Cada contrato tiene una referencia, por ejemplo ALQ-42. El inquilino la escribe en el motivo.
        Si paga con el link de Mercado Pago, el mes se carga solo y te llega el mail. Si transfiere
        al CBU de Macro, el banco no avisa: subí el comprobante y, si el código y el monto coinciden,
        se carga el mes. Lo que cargues a mano o confirmes vos no manda mail.
      </p>
      {error && <Alert variant="danger">{error}</Alert>}
      {notice && <Alert variant="info">{notice}</Alert>}
      {emailConfigured === false && (
        <Alert variant="warning">
          El pago se puede cargar igual. El mail no sale porque falta SMTP o REMINDER_TO_EMAIL.
        </Alert>
      )}

      <Card className="mb-3">
        <Card.Body>
          <Form onSubmit={upload}>
            <Form.Label>Comprobante PDF o CSV de movimientos</Form.Label>
            <Row className="g-2">
              <Col xs={12} md={8}>
                <Form.Control
                  type="file"
                  accept=".pdf,.csv,.txt,image/*"
                  onChange={(e) => setFile(e.target.files?.[0] || null)}
                />
              </Col>
              <Col xs="auto">
                <Button type="submit" disabled={busy || !file}>
                  {busy ? <Spinner size="sm" /> : "Leer"}
                </Button>
              </Col>
            </Row>
            <Form.Text className="text-muted">
              Una foto no se lee sola. En ese caso completá los datos de abajo.
            </Form.Text>
          </Form>
        </Card.Body>
      </Card>

      {(showForm || items.length === 0) && (
        <Card className="mb-3">
          <Card.Body>
            <h3 className="h6">Cargar a mano</h3>
            <Form onSubmit={submitManual}>
              <Row className="g-2">
                <Col xs={12} md={4}>
                  <Form.Label className="small">Monto</Form.Label>
                  <Form.Control
                    required
                    value={form.amount}
                    onChange={(e) => setForm({ ...form, amount: e.target.value })}
                    placeholder="974540.80"
                  />
                </Col>
                <Col xs={12} md={4}>
                  <Form.Label className="small">Fecha</Form.Label>
                  <Form.Control
                    type="date"
                    value={form.paid_on}
                    onChange={(e) => setForm({ ...form, paid_on: e.target.value })}
                  />
                </Col>
                <Col xs={12} md={4}>
                  <Form.Label className="small">Referencia</Form.Label>
                  <Form.Control
                    value={form.reference}
                    onChange={(e) => setForm({ ...form, reference: e.target.value })}
                    placeholder="ALQ-42"
                  />
                </Col>
                <Col xs={12} md={4}>
                  <Form.Label className="small">Nombre</Form.Label>
                  <Form.Control
                    value={form.payer_name}
                    onChange={(e) => setForm({ ...form, payer_name: e.target.value })}
                  />
                </Col>
                <Col xs={12} md={4}>
                  <Form.Label className="small">CUIT</Form.Label>
                  <Form.Control
                    value={form.payer_cuit}
                    onChange={(e) => setForm({ ...form, payer_cuit: e.target.value })}
                    placeholder="27-34821139-6"
                  />
                </Col>
                <Col xs={12} md={4}>
                  <Form.Label className="small">N.º de operación</Form.Label>
                  <Form.Control
                    value={form.operation_number}
                    onChange={(e) => setForm({ ...form, operation_number: e.target.value })}
                  />
                </Col>
              </Row>
              <Button className="mt-3" type="submit" disabled={busy}>
                Cruzar y cargar
              </Button>
            </Form>
          </Card.Body>
        </Card>
      )}

      <ResultList items={items} onConfirm={confirm} />
    </div>
  );
}
