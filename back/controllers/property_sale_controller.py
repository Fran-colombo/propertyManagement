import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from controllers.rental_contract_controller import ALLOWED_CONTRACT_TYPES, CONTRACT_UPLOAD_DIR
from database import get_db
from schemas.saleDTO import (
    CollectSalePaymentDTO,
    CreateSaleInstallmentDTO,
    PaginatedSalesResponse,
    PropertySaleResponse,
    SalesCollectionSummary,
    ShiftSaleDueDatesDTO,
    UpdateBuyerContactDTO,
    UpdateSaleInstallmentDTO,
)
from services.property_sale_service import PropertySaleService

router = APIRouter(prefix="/sales", tags=["Property Sales"])


def get_service(db: Session = Depends(get_db)):
    return PropertySaleService(db)


@router.get("/", response_model=PaginatedSalesResponse)
def list_sales(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    q: Optional[str] = Query(None),
    status: Optional[str] = Query(None, description="PAGADA | PARCIAL | PENDIENTE"),
    keep_managing: Optional[str] = Query(None, description="yes | no"),
    month: Optional[str] = Query(None, description="YYYY-MM, vacío lista todas"),
    collect: Optional[str] = Query(None, description="pending | overdue"),
    service: PropertySaleService = Depends(get_service),
):
    if month:
        parts = month.split("-")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
            raise HTTPException(status_code=400, detail="El mes debe ser YYYY-MM")
        month_num = int(parts[1])
        if month_num < 1 or month_num > 12:
            raise HTTPException(status_code=400, detail="Mes inválido")
    if status and status.strip().upper() not in ("PAGADA", "PARCIAL", "PENDIENTE"):
        raise HTTPException(status_code=400, detail="Estado inválido")
    if collect and collect.strip().lower() not in ("pending", "overdue"):
        raise HTTPException(status_code=400, detail="Cobro inválido. Usá pending u overdue.")
    return service.list_sales(
        page=page,
        page_size=page_size,
        q=q,
        sale_status=status,
        keep_managing=keep_managing,
        month=month or None,
        collect=collect,
    )


@router.get("/summary", response_model=SalesCollectionSummary)
def sales_summary(service: PropertySaleService = Depends(get_service)):
    return service.collection_summary()


@router.get("/{sale_id}", response_model=PropertySaleResponse)
def get_sale(sale_id: int, service: PropertySaleService = Depends(get_service)):
    return service.get_sale(sale_id)


@router.post("/{sale_id}/document", response_model=PropertySaleResponse)
async def upload_sale_document(
    sale_id: int,
    document: UploadFile = File(...),
    service: PropertySaleService = Depends(get_service),
):
    service.get_sale(sale_id)
    content_type = document.content_type or ""
    if content_type not in ALLOWED_CONTRACT_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Archivo inválido. Usá PDF o imagen (jpg/png/webp).",
        )
    ext = os.path.splitext(document.filename or "")[1].lower() or ".bin"
    stored_name = f"sale_{sale_id}_{uuid.uuid4().hex}{ext}"
    data = await document.read()
    if not data:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
    with open(os.path.join(CONTRACT_UPLOAD_DIR, stored_name), "wb") as f:
        f.write(data)
    return service.attach_document(sale_id, f"/uploads/contracts/{stored_name}")


@router.patch("/{sale_id}/buyer-contact", response_model=PropertySaleResponse)
def update_buyer_contact(
    sale_id: int,
    data: UpdateBuyerContactDTO,
    service: PropertySaleService = Depends(get_service),
):
    return service.update_buyer_contact(sale_id, data.buyer_phone, data.buyer_email)


@router.patch(
    "/{sale_id}/installments/{installment_id}",
    response_model=PropertySaleResponse,
)
def update_installment(
    sale_id: int,
    installment_id: int,
    data: UpdateSaleInstallmentDTO,
    service: PropertySaleService = Depends(get_service),
):
    return service.update_installment_due_date(
        sale_id,
        installment_id,
        due_date=data.due_date,
        amount=data.amount,
        amount_paid=data.amount_paid,
        paid_at=data.paid_at,
        move_to_end=data.move_to_end,
        reset_payment=data.reset_payment,
        kind=data.kind,
    )


@router.post("/{sale_id}/shift-due-dates", response_model=PropertySaleResponse)
def shift_due_dates(
    sale_id: int,
    data: ShiftSaleDueDatesDTO,
    service: PropertySaleService = Depends(get_service),
):
    return service.shift_installment_due_dates(sale_id, data.months)


@router.post(
    "/{sale_id}/installments",
    response_model=PropertySaleResponse,
)
def add_installment(
    sale_id: int,
    data: CreateSaleInstallmentDTO,
    service: PropertySaleService = Depends(get_service),
):
    return service.add_installment(
        sale_id,
        due_date=data.due_date,
        amount=data.amount,
        kind=data.kind,
        paid=data.paid,
        payment_method=data.payment_method,
        received_by=data.received_by,
    )


@router.delete(
    "/{sale_id}/installments/{installment_id}",
    response_model=PropertySaleResponse,
)
def delete_installment(
    sale_id: int,
    installment_id: int,
    service: PropertySaleService = Depends(get_service),
):
    return service.delete_installment(sale_id, installment_id)


@router.post(
    "/{sale_id}/installments/{installment_id}/pay",
    response_model=PropertySaleResponse,
)
def collect_installment(
    sale_id: int,
    installment_id: int,
    data: CollectSalePaymentDTO,
    service: PropertySaleService = Depends(get_service),
):
    return service.collect_installment(sale_id, installment_id, data)
