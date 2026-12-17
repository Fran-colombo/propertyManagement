from datetime import date
from typing import List, Optional
from pydantic import BaseModel, Field
from schemas.enums.enums import CurrencyEnum


def _empty_payment_list():
    return []


class SaleInstallmentInput(BaseModel):
    due_date: date
    amount: float = Field(..., gt=0)
    paid: bool = False
    kind: Optional[str] = "cuota"


class SellPropertyDTO(BaseModel):
    keep_managing: bool = True
    buyer_owner_id: Optional[int] = None
    buyer_name: Optional[str] = None
    buyer_phone: Optional[str] = None
    buyer_email: Optional[str] = None
    sale_date: date
    currency: CurrencyEnum
    total_amount: float = Field(..., gt=0)
    notes: Optional[str] = None
    installments: List[SaleInstallmentInput]
    payment_method: str = "transferencia"
    received_by: Optional[str] = "DUENO"


class CollectSalePaymentDTO(BaseModel):
    amount: Optional[float] = Field(None, gt=0)
    method: str = "transferencia"
    received_by: Optional[str] = "DUENO"
    notes: Optional[str] = None
    paid_at: Optional[date] = None
    overpay_reason: Optional[str] = None
    overpay_note: Optional[str] = None


class UpdateSaleInstallmentDTO(BaseModel):
    due_date: Optional[date] = None
    amount: Optional[float] = Field(None, gt=0)
    amount_paid: Optional[float] = Field(None, ge=0)
    paid_at: Optional[date] = None
    move_to_end: bool = False
    reset_payment: bool = False
    kind: Optional[str] = None


class ShiftSaleDueDatesDTO(BaseModel):
    months: int = Field(..., description="-1 o 1")


class UpdateBuyerContactDTO(BaseModel):
    buyer_phone: Optional[str] = None
    buyer_email: Optional[str] = None


class CreateSaleInstallmentDTO(BaseModel):
    due_date: date
    amount: float = Field(..., gt=0)
    kind: Optional[str] = "cuota"
    paid: bool = False
    payment_method: str = "transferencia"
    received_by: Optional[str] = "DUENO"


class SaleInstallmentPaymentResponse(BaseModel):
    id: int
    amount: float
    date: Optional[date] = None
    method: Optional[str] = None
    notes: Optional[str] = None


class SaleInstallmentResponse(BaseModel):
    id: int
    due_date: date
    amount: float
    amount_paid: float
    remaining: float
    paid_at: Optional[date] = None
    method: Optional[str] = None
    received_by: Optional[str] = None
    notes: Optional[str] = None
    kind: str = "cuota"
    payments: List[SaleInstallmentPaymentResponse] = Field(default_factory=_empty_payment_list)


class PropertySaleResponse(BaseModel):
    id: int
    property_id: Optional[int] = None
    garage_id: Optional[int] = None
    garage_number: Optional[str] = None
    target_kind: str = "propiedad"
    property_direction: str
    property_address: Optional[str] = None
    property_floor: Optional[str] = None
    property_apartment: Optional[str] = None
    seller_owner_id: Optional[int] = None
    seller_name: Optional[str] = None
    buyer_owner_id: Optional[int] = None
    buyer_name: Optional[str] = None
    buyer_phone: Optional[str] = None
    buyer_email: Optional[str] = None
    sale_date: date
    currency: str
    total_amount: float
    amount_paid: float
    remaining: float
    keep_managing: bool
    status: str
    notes: Optional[str] = None
    document_path: Optional[str] = None
    installments: List[SaleInstallmentResponse] = []


class PaginatedSalesResponse(BaseModel):
    items: List[PropertySaleResponse]
    total: int
    page: int
    page_size: int
    pages: int
    pending_sales: int = 0
    pending_installments: int = 0
    overdue_installments: int = 0


class SalesCollectionSummary(BaseModel):
    pending_sales: int
    pending_installments: int
    overdue_installments: int
