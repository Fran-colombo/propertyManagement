from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_deps import get_current_user
from database import get_db
from services import reconciliation_service as reconciliation

router = APIRouter(prefix="/reconciliation", tags=["Reconciliation"])


class ManualNotice(BaseModel):
    amount: float = Field(gt=0)
    paid_on: Optional[date] = None
    payer_name: Optional[str] = None
    payer_cuit: Optional[str] = None
    reference: Optional[str] = None
    operation_number: Optional[str] = None
    concept: Optional[str] = None


class ConfirmNotice(BaseModel):
    external_id: str = Field(min_length=3)
    period_id: int


@router.post("/contracts/{contract_id}/payment-link")
def payment_link(
    contract_id: int,
    db: Session = Depends(get_db),
    _user: dict = Depends(get_current_user),
):
    return reconciliation.create_payment_link(db, contract_id)


@router.post("/mercadopago/webhook")
async def mercadopago_webhook(request: Request, db: Session = Depends(get_db)):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    data = body.get("data") or {}
    payment_id = data.get("id") or request.query_params.get("data.id") or request.query_params.get("id")
    topic = str(
        body.get("type")
        or body.get("topic")
        or request.query_params.get("type")
        or request.query_params.get("topic")
        or ""
    )
    if topic and topic not in ("payment", "payment.created", "payment.updated"):
        return {"ok": True}
    if not payment_id:
        return {"ok": True}
    payment = reconciliation.fetch_mp_payment(str(payment_id))
    result = reconciliation.apply_mp_payment(db, payment)
    return {"ok": True, "result": result.get("status")}


@router.post("/import")
async def import_notice(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _user: dict = Depends(get_current_user),
):
    raw = await file.read()
    if len(raw) > 8_000_000:
        raise HTTPException(status_code=400, detail="El archivo es demasiado grande")
    return reconciliation.import_bytes(db, file.filename or "", file.content_type or "", raw)


@router.post("/manual")
def manual_notice(
    data: ManualNotice,
    db: Session = Depends(get_db),
    _user: dict = Depends(get_current_user),
):
    return reconciliation.submit_manual(db, data)


@router.post("/confirm")
def confirm_notice(
    data: ConfirmNotice,
    db: Session = Depends(get_db),
    _user: dict = Depends(get_current_user),
):
    return reconciliation.confirm_review(db, data.external_id, data.period_id)
