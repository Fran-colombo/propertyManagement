"""Match a Mercado Pago payment or a transfer receipt to an open rent month."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload

from models.contract import RentalContract
from models.contract_period import ContractPeriod
from models.incoming_payment import IncomingPayment
from models.person import Tenant
from schemas.enums.enums import PaymentStatusEnum
from services.email_service import send_email, smtp_configured, reminder_to_email
from utils.contract_display import contract_location_label

MONTHS_ES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
CLOSED = {
    PaymentStatusEnum.PAGADO.value,
    PaymentStatusEnum.CONTRATO_TERMINADO.value,
}


@dataclass
class Movement:
    external_id: str
    amount: float
    paid_on: Optional[date]
    payer_name: str
    payer_cuit: str
    reference: str
    concept: str
    source: str


def mp_token() -> str:
    return (os.getenv("MP_ACCESS_TOKEN") or "").strip()


def public_base_url() -> str:
    return (os.getenv("APP_PUBLIC_URL") or "").strip().rstrip("/")


def digits_only(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def parse_amount(raw) -> Optional[float]:
    text = str(raw or "").strip()
    text = re.sub(r"[^\d,.\-]", "", text)
    if not text or text in ("-", ".", ","):
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        left, right = text.rsplit(",", 1)
        text = left.replace(".", "") + "." + right
    else:
        parts = text.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3):
            text = "".join(parts)
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def parse_date(raw) -> Optional[date]:
    text = str(raw or "").strip().lower()
    if not text:
        return None
    named = re.search(r"(\d{1,2})\s*[/\-]\s*([a-záéíóú]+)\s*[/\-]\s*(\d{4})", text)
    if named:
        month = MONTHS_ES.get(named.group(2))
        if month:
            return date(int(named.group(3)), month, int(named.group(1)))
    numeric = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if numeric:
        return date(int(numeric.group(1)), int(numeric.group(2)), int(numeric.group(3)))
    dmy = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", text)
    if dmy:
        day, month, year = int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3))
        if year < 100:
            year += 2000
        if month > 12 and day <= 12:
            day, month = month, day
        try:
            return date(year, month, day)
        except ValueError:
            return None
    return None


def _status_value(status) -> str:
    return status.value if hasattr(status, "value") else str(status or "")


def _external_id(*parts) -> str:
    raw = "|".join(str(part or "").strip().lower() for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _reference_in(text) -> str:
    match = re.search(r"ALQ\s*[- ]?\s*(\d+)", str(text or ""), re.IGNORECASE)
    return f"ALQ-{int(match.group(1))}" if match else ""


def _cuits_in(text) -> list[str]:
    found = re.findall(r"\d{2}-?\d{7,8}-?\d", str(text or ""))
    return [digits_only(item) for item in found if digits_only(item)]


def parse_receipt_text(text: str, source: str = "receipt") -> list[Movement]:
    body = str(text or "").replace("\x00", " ")
    amount_match = re.search(r"\$\s*([\d\.]+,\d{2})", body)
    amount = parse_amount(amount_match.group(1) if amount_match else "")
    if amount is None:
        amounts = [parse_amount(item) for item in re.findall(r"[\d\.]{1,15},\d{2}", body)]
        amounts = [item for item in amounts if item and item > 0]
        amount = amounts[0] if amounts else None
    paid_on = parse_date(body)
    cuits = _cuits_in(body)
    payer_cuit = cuits[0] if cuits else ""
    reference = _reference_in(body)
    motivo = ""
    motivo_match = re.search(r"Motivo:\s*(.+)", body, re.IGNORECASE)
    if motivo_match:
        motivo = motivo_match.group(1).strip().splitlines()[0]
        if not reference:
            reference = _reference_in(motivo)
    operation = ""
    op_match = re.search(
        r"operaci[oó]n[^\d]{0,40}(\d{6,})",
        body,
        re.IGNORECASE,
    )
    if op_match:
        operation = op_match.group(1)
    code_match = re.search(
        r"identificaci[oó]n\s*([A-Z0-9]{8,})",
        body,
        re.IGNORECASE,
    )
    ident = code_match.group(1) if code_match else ""
    payer_name = ""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if line.lower() == "mercado pago" and index > 0:
            candidate = lines[index - 1]
            if "origen" not in candidate.lower() and "comprobante" not in candidate.lower():
                payer_name = candidate
                break
    if amount is None and not reference and not payer_cuit:
        return []
    external = operation or ident or _external_id(paid_on, amount, payer_cuit, motivo, reference)
    concept = " ".join(part for part in (motivo, payer_name, reference) if part).strip()
    return [
        Movement(
            external_id=external,
            amount=amount or 0,
            paid_on=paid_on,
            payer_name=payer_name,
            payer_cuit=payer_cuit,
            reference=reference,
            concept=concept[:240],
            source=source,
        )
    ]


def parse_movements_csv(raw: bytes) -> list[Movement]:
    sample = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(sample[:2048], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(sample), dialect=dialect)
    if not reader.fieldnames:
        return []
    fields = {name: (name or "").strip().lower() for name in reader.fieldnames}

    def pick(*needles):
        for original, lowered in fields.items():
            if any(needle in lowered for needle in needles):
                return original
        return None

    date_col = pick("fecha", "date")
    concept_col = pick("concepto", "descrip", "detalle", "referencia", "motivo")
    credit_col = pick("credito", "crédito", "haber", "ingreso")
    amount_col = pick("importe", "monto", "amount")
    movements = []
    for row in reader:
        concept = str(row.get(concept_col) or "") if concept_col else ""
        credit = parse_amount(row.get(credit_col)) if credit_col else None
        amount = credit if credit is not None else parse_amount(row.get(amount_col) if amount_col else None)
        if amount is None or amount <= 0:
            continue
        paid_on = parse_date(row.get(date_col) if date_col else "")
        cuits = _cuits_in(concept)
        reference = _reference_in(concept)
        external = _external_id(paid_on, amount, concept)
        movements.append(
            Movement(
                external_id=external,
                amount=amount,
                paid_on=paid_on,
                payer_name="",
                payer_cuit=cuits[0] if cuits else "",
                reference=reference,
                concept=concept[:240],
                source="statement",
            )
        )
    return movements


def _open_periods(db: Session, contract_id: int) -> list[ContractPeriod]:
    rows = (
        db.query(ContractPeriod)
        .filter(ContractPeriod.contract_id == contract_id)
        .order_by(ContractPeriod.start_date.asc())
        .all()
    )
    return [row for row in rows if _status_value(row.payment_status) not in CLOSED]


def _remaining(period: ContractPeriod) -> float:
    return round(max(0.0, (period.total_amount or 0) - (period.amount_paid or 0)), 2)


def _oldest_amount_match(periods: list[ContractPeriod], amount: float) -> Optional[ContractPeriod]:
    if amount <= 0:
        return None
    for period in periods:
        if abs(_remaining(period) - amount) <= 1:
            return period
    return None


def _period_label(period: ContractPeriod) -> str:
    contract = period.contract
    tenant = contract.tenant.name if contract and contract.tenant else "Sin inquilino"
    where = contract_location_label(contract) if contract else ""
    span = ""
    if period.start_date:
        span = period.start_date.strftime("%m/%Y")
    return " · ".join(part for part in (tenant, where, span) if part)


def _contract_by_code(db: Session, code: str) -> Optional[RentalContract]:
    match = re.search(r"(\d+)$", code or "")
    if not match:
        return None
    contract = (
        db.query(RentalContract)
        .options(joinedload(RentalContract.tenant))
        .filter(RentalContract.id == int(match.group(1)))
        .first()
    )
    return contract


def _contracts_by_cuit(db: Session, cuit: str) -> list[RentalContract]:
    target = digits_only(cuit)
    if len(target) < 10:
        return []
    tenants = db.query(Tenant).filter(Tenant.status == 1).all()
    ids = [tenant.id for tenant in tenants if digits_only(tenant.cuit) == target]
    if not ids:
        return []
    return (
        db.query(RentalContract)
        .options(joinedload(RentalContract.tenant))
        .filter(RentalContract.tenant_id.in_(ids), RentalContract.status == 1)
        .all()
    )


def _contracts_by_name(db: Session, name: str) -> list[RentalContract]:
    cleaned = re.sub(r"\s+", " ", (name or "").strip().lower())
    if len(cleaned) < 4:
        return []
    tenants = db.query(Tenant).filter(Tenant.status == 1).all()
    ids = []
    for tenant in tenants:
        tenant_name = re.sub(r"\s+", " ", (tenant.name or "").strip().lower())
        if tenant_name and (tenant_name in cleaned or cleaned in tenant_name):
            ids.append(tenant.id)
    if not ids:
        return []
    return (
        db.query(RentalContract)
        .options(joinedload(RentalContract.tenant))
        .filter(RentalContract.tenant_id.in_(ids), RentalContract.status == 1)
        .all()
    )


def _suggestion(period: ContractPeriod) -> dict:
    return {
        "period_id": period.id,
        "label": _period_label(period),
        "remaining": _remaining(period),
    }


def classify(db: Session, movement: Movement) -> dict:
    """Reference or CUIT plus one matching month can be loaded. Name or amount alone cannot."""
    contracts = []
    strong = False
    if movement.reference:
        contract = _contract_by_code(db, movement.reference)
        if contract:
            contracts = [contract]
            strong = True
    if not contracts and movement.payer_cuit:
        contracts = _contracts_by_cuit(db, movement.payer_cuit)
        strong = len(contracts) == 1
    name_only = False
    if not contracts and movement.payer_name:
        contracts = _contracts_by_name(db, movement.payer_name)
        name_only = True
        strong = False
    period = None
    if len(contracts) == 1 and strong:
        period = _oldest_amount_match(_open_periods(db, contracts[0].id), movement.amount)
    suggestions = []
    for contract in contracts[:3]:
        for open_period in _open_periods(db, contract.id)[:4]:
            suggestions.append(_suggestion(open_period))
    return {
        "auto": bool(period) and strong and not name_only,
        "period": period,
        "suggestions": suggestions[:8],
    }


def _existing(db: Session, external_id: str) -> Optional[IncomingPayment]:
    return (
        db.query(IncomingPayment)
        .filter(IncomingPayment.external_id == external_id)
        .first()
    )


def _notify(subject: str, body: str) -> bool:
    if not smtp_configured():
        return False
    try:
        send_email(reminder_to_email(), subject, body)
        return True
    except Exception as exc:
        print(f"[reconciliation] mail failed: {exc}", flush=True)
        return False


def _pay_period(db: Session, period: ContractPeriod, movement: Movement) -> None:
    from controllers.contract_period_controller import PaymentData
    from controllers.transaction_controller import register_payment

    remaining = _remaining(period)
    if remaining <= 0.009:
        raise HTTPException(status_code=400, detail="Ese mes ya está pago")
    pay = remaining
    if movement.amount > 0 and movement.amount + 1 < remaining:
        pay = movement.amount
    note = " ".join(
        part
        for part in (
            "Transferencia.",
            movement.reference,
            movement.payer_name,
            f"CUIT {movement.payer_cuit}" if movement.payer_cuit else "",
            movement.concept,
        )
        if part
    )[:240]
    register_payment(
        period.id,
        PaymentData(
            amount=pay,
            method="transferencia",
            reference=note,
            payment_date=movement.paid_on,
            received_by="DUENO",
        ),
        db,
    )


def _store(db: Session, movement: Movement, status: str, period_id: Optional[int]) -> IncomingPayment:
    row = _existing(db, movement.external_id)
    if row is None:
        row = IncomingPayment(external_id=movement.external_id, source=movement.source)
        db.add(row)
    row.amount = movement.amount
    row.paid_on = movement.paid_on
    row.payer_name = movement.payer_name or None
    row.payer_cuit = movement.payer_cuit or None
    row.reference = movement.reference or None
    row.note = movement.concept or None
    row.status = status
    row.period_id = period_id
    return row


def _item(movement: Movement, **extra) -> dict:
    payload = {
        "external_id": movement.external_id,
        "amount": movement.amount,
        "paid_on": movement.paid_on.isoformat() if movement.paid_on else None,
        "payer_name": movement.payer_name,
        "payer_cuit": movement.payer_cuit,
        "reference": movement.reference,
        "concept": movement.concept,
        "status": extra.get("status"),
        "detail": extra.get("detail") or "",
        "period_id": extra.get("period_id"),
        "suggestions": extra.get("suggestions") or [],
        "email_sent": extra.get("email_sent", False),
    }
    return payload


def process_movement(
    db: Session,
    movement: Movement,
    *,
    force_period: Optional[ContractPeriod] = None,
    notify: bool = True,
) -> dict:
    previous = _existing(db, movement.external_id)
    if previous and previous.status == "applied" and force_period is None:
        return _item(
            movement,
            status="duplicate",
            detail="Esa transferencia ya estaba cargada.",
            period_id=previous.period_id,
        )
    if previous and previous.status == "review" and force_period is None:
        decision = classify(db, movement)
        return _item(
            movement,
            status="review",
            detail="Sigue pendiente de confirmar.",
            suggestions=decision["suggestions"],
        )

    decision = classify(db, movement)
    period = force_period or (decision["period"] if decision["auto"] else None)
    if period is None:
        _store(db, movement, "review", None)
        db.commit()
        who = movement.payer_name or movement.reference or movement.payer_cuit or "sin identificar"
        email_sent = False
        if notify:
            email_sent = _notify(
                f"Transferencia para confirmar: {who}",
                (
                    f"Entró ${movement.amount:,.2f} y no se cargó sola.\n"
                    f"Referencia: {movement.reference or '—'}\n"
                    f"CUIT: {movement.payer_cuit or '—'}\n"
                    f"Nombre: {movement.payer_name or '—'}\n"
                    f"Detalle: {movement.concept or '—'}\n"
                    "Confirmala en Caja → Conciliar."
                ),
            )
        return _item(
            movement,
            status="review",
            detail="No se cargó. Hace falta confirmar el mes.",
            suggestions=decision["suggestions"],
            email_sent=email_sent,
        )

    label = _period_label(period)
    _store(db, movement, "applied", period.id)
    _pay_period(db, period, movement)
    email_sent = False
    if notify:
        email_sent = _notify(
            f"Alquiler cargado: {label}",
            (
                f"Se cargó ${movement.amount:,.2f} como transferencia.\n"
                f"{label}\n"
                f"Referencia: {movement.reference or '—'}\n"
                f"Detalle: {movement.concept or '—'}"
            ),
        )
    return _item(
        movement,
        status="applied",
        detail=f"Se cargó {label}.",
        period_id=period.id,
        email_sent=email_sent,
    )


def import_bytes(db: Session, filename: str, content_type: str, raw: bytes) -> dict:
    name = (filename or "").lower()
    kind = (content_type or "").lower()
    if kind.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
        return {
            "needs_input": True,
            "email_configured": smtp_configured(),
            "detail": "De la foto no se lee el texto. Completá monto, fecha, nombre, CUIT y número de operación.",
            "items": [],
        }
    if name.endswith((".xlsx", ".xls")):
        raise HTTPException(
            status_code=400,
            detail="El Excel de Macro hay que guardarlo como CSV y subirlo así.",
        )
    movements = []
    if name.endswith(".csv") or "csv" in kind or _looks_like_csv(raw):
        movements = parse_movements_csv(raw)
    else:
        text = raw.decode("utf-8", errors="replace")
        if name.endswith(".pdf") or "pdf" in kind or raw[:4] == b"%PDF":
            text = _pdf_text(raw)
        movements = parse_receipt_text(text)
    if not movements:
        return {
            "needs_input": True,
            "email_configured": smtp_configured(),
            "detail": "No encontré un monto en el archivo. Completá los datos a mano.",
            "items": [],
        }
    items = []
    for movement in movements:
        try:
            items.append(process_movement(db, movement))
        except HTTPException as exc:
            db.rollback()
            items.append(_item(movement, status="review", detail=str(exc.detail)))
    return {
        "needs_input": False,
        "email_configured": smtp_configured(),
        "detail": "",
        "items": items,
    }


def _looks_like_csv(raw: bytes) -> bool:
    head = raw[:500].decode("utf-8", errors="replace").lower()
    return "fecha" in head and (";" in head or "," in head)


def _pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def submit_manual(db: Session, data) -> dict:
    amount = round(float(data.amount or 0), 2)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="El monto tiene que ser mayor a 0")
    operation = digits_only(data.operation_number)
    reference = (data.reference or "").strip().upper()
    if reference and not reference.startswith("ALQ-"):
        found = _reference_in(reference)
        reference = found or reference
    external = operation or _external_id(data.paid_on, amount, data.payer_cuit, data.payer_name, reference)
    movement = Movement(
        external_id=external,
        amount=amount,
        paid_on=data.paid_on,
        payer_name=(data.payer_name or "").strip(),
        payer_cuit=digits_only(data.payer_cuit),
        reference=reference,
        concept=(data.concept or "").strip()[:240],
        source="manual",
    )
    item = process_movement(db, movement, notify=False)
    return {"needs_input": False, "email_configured": smtp_configured(), "detail": "", "items": [item]}


def confirm_review(db: Session, external_id: str, period_id: int) -> dict:
    row = _existing(db, external_id)
    if not row:
        raise HTTPException(status_code=404, detail="No está ese aviso")
    if row.status == "applied":
        raise HTTPException(status_code=400, detail="Esa transferencia ya se cargó")
    period = db.query(ContractPeriod).get(period_id)
    if not period:
        raise HTTPException(status_code=404, detail="Período no encontrado")
    movement = Movement(
        external_id=row.external_id,
        amount=row.amount or 0,
        paid_on=row.paid_on,
        payer_name=row.payer_name or "",
        payer_cuit=row.payer_cuit or "",
        reference=row.reference or "",
        concept=row.note or "",
        source=row.source or "receipt",
    )
    return process_movement(db, movement, force_period=period, notify=False)


def create_payment_link(db: Session, contract_id: int) -> dict:
    contract = (
        db.query(RentalContract)
        .options(joinedload(RentalContract.tenant))
        .filter(RentalContract.id == contract_id)
        .first()
    )
    if not contract:
        raise HTTPException(status_code=404, detail="Contrato no encontrado")
    if not contract.payment_code:
        contract.payment_code = f"ALQ-{contract.id}"
        db.commit()
    token = mp_token()
    if not token:
        raise HTTPException(
            status_code=400,
            detail="Falta MP_ACCESS_TOKEN. Sin eso no se puede armar el link de Mercado Pago.",
        )
    open_rows = _open_periods(db, contract.id)
    target = next((row for row in open_rows if _remaining(row) > 0.009), None)
    amount = round(_remaining(target) if target else float(contract.base_rent or 0), 2)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Ese contrato no tiene un mes pendiente para cobrar")
    currency = getattr(contract.currency, "value", contract.currency)
    currency_id = "USD" if str(currency or "").upper() in ("DOLARES", "USD", "DOLAR") else "ARS"
    payload = {
        "items": [
            {
                "title": f"Alquiler {contract.payment_code}",
                "quantity": 1,
                "currency_id": currency_id,
                "unit_price": amount,
            }
        ],
        "external_reference": contract.payment_code,
    }
    base = public_base_url()
    if base.startswith("https://"):
        payload["notification_url"] = f"{base}/reconciliation/mercadopago/webhook"
    request = urllib.request.Request(
        "https://api.mercadopago.com/checkout/preferences",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise HTTPException(status_code=502, detail=f"Mercado Pago rechazó el link. {detail}") from exc
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=502, detail="No se pudo hablar con Mercado Pago.") from exc
    return {
        "url": data.get("init_point") or data.get("sandbox_init_point"),
        "code": contract.payment_code,
        "amount": amount,
        "webhook": base.startswith("https://"),
        "period_id": target.id if target else None,
    }


def fetch_mp_payment(payment_id: str) -> dict:
    token = mp_token()
    if not token:
        raise HTTPException(status_code=400, detail="Falta MP_ACCESS_TOKEN")
    request = urllib.request.Request(
        f"https://api.mercadopago.com/v1/payments/{payment_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Mercado Pago no devolvió el pago.") from exc


def apply_mp_payment(db: Session, payment: dict) -> dict:
    if str(payment.get("status") or "") != "approved":
        return {"status": "ignored", "detail": "El pago todavía no está aprobado."}
    payer = payment.get("payer") or {}
    identification = payer.get("identification") or {}
    name = " ".join(
        part for part in (payer.get("first_name"), payer.get("last_name")) if part
    ).strip()
    approved = payment.get("date_approved") or payment.get("date_created") or ""
    paid_on = None
    if approved:
        try:
            paid_on = datetime.fromisoformat(str(approved).replace("Z", "+00:00")).date()
        except ValueError:
            paid_on = parse_date(str(approved)[:10])
    movement = Movement(
        external_id=str(payment.get("id")),
        amount=round(float(payment.get("transaction_amount") or 0), 2),
        paid_on=paid_on,
        payer_name=name,
        payer_cuit=digits_only(identification.get("number")),
        reference=str(payment.get("external_reference") or ""),
        concept=str(payment.get("description") or ""),
        source="mercadopago",
    )
    return process_movement(db, movement)
