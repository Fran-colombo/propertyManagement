from datetime import date
from math import ceil
from typing import Optional

from dateutil.relativedelta import relativedelta
from fastapi import HTTPException, status
from sqlalchemy import and_, extract, func, literal, or_
from sqlalchemy.orm import Session, joinedload

from models.person import Owner
from models.property import Garage, Property
from models.property_sale import PropertySale, PropertySalePayment
from models.transaction_history import TransactionHistory
from schemas.saleDTO import (
    CollectSalePaymentDTO,
    PaginatedSalesResponse,
    PropertySaleResponse,
    SaleInstallmentPaymentResponse,
    SaleInstallmentResponse,
    SellPropertyDTO,
)
from services.transaction_service import normalize_currency, normalize_received_by
from utils.contract_display import garage_display_label, property_display_label


def _round2(value) -> float:
    return round(float(value or 0), 2)


def _sale_payment_status(total: float, paid: float) -> str:
    if paid + 0.009 >= total:
        return "PAGADA"
    if paid > 0.009:
        return "PARCIAL"
    return "PENDIENTE"


def _normalize_kind(value) -> str:
    text = str(value or "cuota").strip().lower()
    if text in (
        "adelanto",
        "anticipo",
        "saldo_anticipo",
        "saldo anticipo",
        "cuota_anticipo",
        "cuota anticipo",
        "advance",
        "down_payment",
    ):
        return "adelanto"
    return "cuota"


def _installment_remaining(inst: PropertySalePayment) -> float:
    return max(0.0, _round2((inst.amount or 0) - (inst.amount_paid or 0)))


def _installment_sort_key(inst: PropertySalePayment):
    adelanto_first = 0 if _normalize_kind(getattr(inst, "kind", None)) == "adelanto" else 1
    return (adelanto_first, inst.due_date or date.max, inst.id or 0)


class PropertySaleService:
    def __init__(self, db: Session):
        self.db = db

    def _property_label(self, prop: Property) -> str:
        parts = [prop.direction or "Sin dirección"]
        if prop.floor:
            parts.append(f"Piso {prop.floor}")
        if prop.apartment:
            parts.append(f"Depto {prop.apartment}")
        return " · ".join(parts)

    def _sale_label(self, sale: PropertySale) -> str:
        if sale.garage_id and sale.garage:
            return garage_display_label(sale.garage)
        return self._property_label(sale.property) if sale.property else "Sin dirección"

    def _installment_payments(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        history_rows: Optional[list] = None,
    ):
        try:
            rows = sorted(
                self._history_rows_for_installment(sale, inst, history_rows),
                key=lambda r: (r.date or date.min, r.id or 0),
            )
            out = []
            for row in rows:
                amount = _round2(getattr(row, "amount", 0))
                if amount <= 0.009 or not getattr(row, "id", None):
                    continue
                out.append(
                    SaleInstallmentPaymentResponse(
                        id=int(row.id),
                        amount=amount,
                        date=getattr(row, "date", None),
                        method=getattr(row, "method", None),
                        notes=getattr(row, "notes", None),
                    )
                )
            return out
        except Exception:
            return []

    def _to_response(
        self, sale: PropertySale, *, include_payments: bool = True
    ) -> PropertySaleResponse:
        paid = _round2(sum(inst.amount_paid or 0 for inst in sale.installments))
        total = _round2(sale.total_amount)
        garage = sale.garage if sale.garage_id else None
        prop = garage.property if garage else sale.property
        seller = sale.seller
        buyer = sale.buyer
        history_rows = []
        if include_payments:
            try:
                history_rows = self._sale_history_rows(sale)
            except Exception:
                history_rows = []
        return PropertySaleResponse(
            id=sale.id,
            property_id=sale.property_id,
            garage_id=sale.garage_id,
            garage_number=garage.number if garage else None,
            target_kind="cochera" if garage else "propiedad",
            property_direction=self._sale_label(sale),
            property_address=prop.direction if prop else None,
            property_floor=None if garage or not prop else prop.floor,
            property_apartment=None if garage or not prop else prop.apartment,
            seller_owner_id=sale.seller_owner_id,
            seller_name=seller.name if seller else None,
            buyer_owner_id=sale.buyer_owner_id,
            buyer_name=sale.buyer_name or (buyer.name if buyer else None),
            buyer_phone=sale.buyer_phone or (buyer.phone if buyer else None),
            buyer_email=sale.buyer_email or (buyer.email if buyer else None),
            sale_date=sale.sale_date,
            currency=normalize_currency(sale.currency),
            total_amount=total,
            amount_paid=paid,
            remaining=max(0.0, _round2(total - paid)),
            keep_managing=bool(sale.keep_managing),
            status=sale.status,
            notes=sale.notes,
            document_path=getattr(sale, "document_path", None),
            installments=[
                SaleInstallmentResponse(
                    id=inst.id,
                    due_date=inst.due_date,
                    amount=_round2(inst.amount),
                    amount_paid=_round2(inst.amount_paid),
                    remaining=max(0.0, _round2((inst.amount or 0) - (inst.amount_paid or 0))),
                    paid_at=inst.paid_at,
                    method=inst.method,
                    received_by=inst.received_by,
                    notes=inst.notes,
                    kind=_normalize_kind(getattr(inst, "kind", None)),
                    payments=(
                        self._installment_payments(sale, inst, history_rows)
                        if include_payments
                        else []
                    ),
                )
                for inst in sorted(sale.installments, key=_installment_sort_key)
            ],
        )

    def _load_sale(self, sale_id: int) -> PropertySale:
        sale = (
            self.db.query(PropertySale)
            .options(
                joinedload(PropertySale.property),
                joinedload(PropertySale.garage).joinedload(Garage.property),
                joinedload(PropertySale.seller),
                joinedload(PropertySale.buyer),
                joinedload(PropertySale.installments),
            )
            .filter(PropertySale.id == sale_id)
            .first()
        )
        if not sale:
            raise HTTPException(status_code=404, detail="Venta no encontrada")
        return sale

    def attach_document(self, sale_id: int, document_path: str) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        sale.document_path = document_path
        self.db.commit()
        return self._to_response(self._load_sale(sale_id))

    def update_buyer_contact(
        self, sale_id: int, phone: Optional[str], email: Optional[str]
    ) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        sale.buyer_phone = (phone or "").strip() or None
        sale.buyer_email = (email or "").strip() or None
        self.db.commit()
        return self._to_response(self._load_sale(sale_id))

    def _sale_paid_total(self, sale_id: int) -> float:
        self.db.flush()
        return _round2(
            self.db.query(func.coalesce(func.sum(PropertySalePayment.amount_paid), 0.0))
            .filter(PropertySalePayment.sale_id == sale_id)
            .scalar()
        )

    def _sync_sale_history(self, sale: PropertySale) -> None:
        paid = self._sale_paid_total(sale.id)
        status = _sale_payment_status(sale.total_amount or 0, paid)
        sale.status = status
        (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.sale_id == sale.id)
            .update(
                {
                    TransactionHistory.period_amount_paid: paid,
                    TransactionHistory.period_total_amount: sale.total_amount,
                    TransactionHistory.period_payment_status: status,
                },
                synchronize_session=False,
            )
        )

    def _refresh_sale_status(self, sale: PropertySale) -> None:
        paid = self._sale_paid_total(sale.id)
        sale.status = _sale_payment_status(sale.total_amount or 0, paid)
        self._sync_sale_history(sale)

    def _record_history(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        amount: float,
        paid_at: date,
        method: str,
        received_by: str,
        notes: Optional[str],
    ) -> None:
        seller = sale.seller
        what = "cochera" if sale.garage_id else "propiedad"
        buyer_name = sale.buyer_name or (sale.buyer.name if sale.buyer else "Comprador")
        receiver = normalize_received_by(received_by)
        remitted = receiver != "INTERMEDIARIO"
        paid_total = self._sale_paid_total(sale.id)
        self.db.add(
            TransactionHistory(
                transaction_id=None,
                amount=amount,
                date=paid_at,
                method="venta",
                notes=notes
                or (
                    f"Venta de {what}. Adelanto pactado."
                    if _normalize_kind(getattr(inst, "kind", None)) == "adelanto"
                    else f"Venta de {what}. Cuota vto {inst.due_date.isoformat()}."
                ),
                contract_id=None,
                owner_id=seller.id if seller else None,
                owner_name=seller.name if seller else "Dueño vendedor",
                tenant_id=sale.buyer_owner_id,
                tenant_name=buyer_name,
                property_direction=self._sale_label(sale),
                period_id=None,
                period_start_date=sale.sale_date,
                period_end_date=inst.due_date,
                period_due_date=inst.due_date,
                period_total_amount=sale.total_amount,
                period_amount_paid=paid_total,
                period_payment_status=_sale_payment_status(sale.total_amount or 0, paid_total),
                currency=normalize_currency(sale.currency),
                received_by=receiver,
                remitted_to_owner=1 if remitted else 0,
                remitted_at=paid_at if remitted else None,
                sale_id=sale.id,
            )
        )
        self.db.flush()
        self._sync_sale_history(sale)

    def sell_property(self, property_id: int, data: SellPropertyDTO) -> PropertySaleResponse:
        prop = (
            self.db.query(Property)
            .options(joinedload(Property.owner), joinedload(Property.garages), joinedload(Property.rental_contract))
            .filter(Property.id == property_id, Property.status == 1)
            .first()
        )
        if not prop:
            raise HTTPException(status_code=404, detail="Propiedad no encontrada")
        mgmt = (prop.management_status or "ACTIVE").upper()
        if mgmt == "SOLD_OUT":
            raise HTTPException(status_code=400, detail="Esta propiedad ya salió de la cartera")

        existing = (
            self.db.query(PropertySale)
            .filter(PropertySale.property_id == property_id)
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=400,
                detail="Esta propiedad ya tiene una venta registrada",
            )

        sale, buyer_owner = self._create_sale(data, property_id=prop.id, seller_owner_id=prop.owner_id)

        if data.keep_managing:
            prop.owner_id = buyer_owner.id
            for garage in prop.garages or []:
                garage.owner_id = buyer_owner.id
            has_lease = bool(prop.rental_contract and prop.rental_contract.status == 1)
            prop.management_status = "ACTIVE" if has_lease else "DELIVERED"
        else:
            self._cancel_for_sale(prop.rental_contract, data.sale_date, "Venta de propiedad")
            prop.management_status = "SOLD_OUT"
            for garage in prop.garages or []:
                garage.status = 0

        return self._commit_sale(sale)

    def sell_garage(self, garage_id: int, data: SellPropertyDTO) -> PropertySaleResponse:
        garage = (
            self.db.query(Garage)
            .options(
                joinedload(Garage.owner),
                joinedload(Garage.property),
                joinedload(Garage.rental_contract),
            )
            .filter(Garage.id == garage_id, Garage.status == 1)
            .first()
        )
        if not garage:
            raise HTTPException(status_code=404, detail="Cochera no encontrada")
        if (garage.management_status or "ACTIVE").upper() == "SOLD_OUT":
            raise HTTPException(status_code=400, detail="Esta cochera ya salió de la cartera")
        existing = (
            self.db.query(PropertySale)
            .filter(PropertySale.garage_id == garage_id)
            .first()
        )
        if existing:
            raise HTTPException(status_code=400, detail="Esta cochera ya tiene una venta registrada")

        contract = garage.rental_contract
        active_lease = bool(contract and contract.status == 1)
        if active_lease and contract.property_id:
            label = property_display_label(contract.property)
            raise HTTPException(
                status_code=400,
                detail=(
                    f"La cochera está incluida en el contrato de {label}; "
                    "editá ese contrato antes de venderla"
                ),
            )

        sale, buyer_owner = self._create_sale(data, garage_id=garage.id, seller_owner_id=garage.owner_id)

        if data.keep_managing:
            garage.owner_id = buyer_owner.id
            garage.management_status = "ACTIVE" if active_lease else "DELIVERED"
        else:
            self._cancel_for_sale(contract, data.sale_date, "Venta de cochera")
            garage.management_status = "SOLD_OUT"

        return self._commit_sale(sale)

    def _cancel_for_sale(self, contract, sale_date: date, reason: str) -> None:
        if not contract or contract.status != 1:
            return
        from services.rental_contract_service import RentalContractService

        RentalContractService(self.db).cancel_contract(
            contract.id,
            cancelled_by="PROPIETARIO",
            reason=reason,
            effective_date=sale_date,
            settlement_amount=0.0,
            settlement_direction="SIN_MONTO",
            waive_remaining_rent=True,
            commit=False,
        )

    def _commit_sale(self, sale: PropertySale) -> PropertySaleResponse:
        try:
            self.db.commit()
        except HTTPException:
            self.db.rollback()
            raise
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"No se pudo registrar la venta: {e}",
            )
        return self._to_response(self._load_sale(sale.id))

    def _create_sale(
        self,
        data: SellPropertyDTO,
        *,
        seller_owner_id: Optional[int],
        property_id: Optional[int] = None,
        garage_id: Optional[int] = None,
    ):
        if not data.installments:
            raise HTTPException(status_code=400, detail="Indicá al menos una cuota o el pago de contado")

        total = _round2(data.total_amount)
        inst_sum = _round2(sum(i.amount for i in data.installments))
        if abs(total - inst_sum) > 0.05:
            raise HTTPException(
                status_code=400,
                detail=f"Las cuotas suman ${inst_sum:,.2f} y el total es ${total:,.2f}",
            )

        currency = normalize_currency(data.currency)
        if currency not in ("PESOS", "DOLARES"):
            raise HTTPException(status_code=400, detail="La venta es en pesos o en dólares, no se mezclan")

        buyer_owner = None
        buyer_name = (data.buyer_name or "").strip() or None
        if data.keep_managing:
            if not data.buyer_owner_id:
                raise HTTPException(
                    status_code=400,
                    detail="Si seguís administrando, el comprador tiene que ser un dueño de Personas",
                )
            buyer_owner = (
                self.db.query(Owner)
                .filter(Owner.id == data.buyer_owner_id, Owner.status == 1)
                .first()
            )
            if not buyer_owner:
                raise HTTPException(status_code=404, detail="El dueño comprador no existe")
            buyer_name = buyer_owner.name
        else:
            if not buyer_name:
                raise HTTPException(
                    status_code=400,
                    detail="Si no seguís administrando, indicá el nombre del comprador",
                )

        sale = PropertySale(
            property_id=property_id,
            garage_id=garage_id,
            seller_owner_id=seller_owner_id,
            buyer_owner_id=buyer_owner.id if buyer_owner else None,
            buyer_name=buyer_name,
            buyer_phone=(data.buyer_phone or "").strip() or None,
            buyer_email=(data.buyer_email or "").strip() or None,
            sale_date=data.sale_date,
            currency=currency,
            total_amount=total,
            keep_managing=bool(data.keep_managing),
            status="PENDIENTE",
            notes=data.notes,
        )
        self.db.add(sale)
        self.db.flush()

        method = (data.payment_method or "transferencia").strip().lower() or "transferencia"
        receiver = normalize_received_by(data.received_by)

        for row in data.installments:
            kind = _normalize_kind(getattr(row, "kind", None))
            inst = PropertySalePayment(
                sale_id=sale.id,
                due_date=row.due_date,
                amount=_round2(row.amount),
                amount_paid=0.0,
                kind=kind,
                notes="Adelanto pactado" if kind == "adelanto" else None,
            )
            self.db.add(inst)
            self.db.flush()
            if row.paid:
                inst.amount_paid = inst.amount
                inst.paid_at = row.due_date
                inst.method = method
                inst.received_by = receiver
                self._record_history(
                    sale, inst, inst.amount, row.due_date, method, receiver, data.notes
                )

        self.db.flush()
        self.db.refresh(sale)
        self._refresh_sale_status(sale)
        return sale, buyer_owner

    def _unpaid_installment_filter(self):
        return PropertySalePayment.amount_paid < PropertySalePayment.amount

    def collection_summary(self) -> dict:
        unpaid = self.db.query(PropertySalePayment).filter(self._unpaid_installment_filter())
        pending_installments = unpaid.count()
        overdue_installments = unpaid.filter(PropertySalePayment.due_date < date.today()).count()
        pending_sales = (
            self.db.query(PropertySale)
            .filter(func.upper(PropertySale.status) != "PAGADA")
            .count()
        )
        return {
            "pending_sales": pending_sales,
            "pending_installments": pending_installments,
            "overdue_installments": overdue_installments,
        }

    def list_sales(
        self,
        page: int = 1,
        page_size: int = 20,
        q: Optional[str] = None,
        sale_status: Optional[str] = None,
        keep_managing: Optional[str] = None,
        month: Optional[str] = None,
        collect: Optional[str] = None,
    ) -> PaginatedSalesResponse:
        page = max(1, page)
        page_size = min(max(1, page_size), 100)
        query = self.db.query(PropertySale)

        if q and q.strip():
            term = f"%{q.strip().lower()}%"
            matching_properties = self.db.query(Property.id).filter(
                or_(
                    func.lower(func.coalesce(Property.direction, "")).like(term),
                    func.lower(func.coalesce(Property.floor, "")).like(term),
                    func.lower(func.coalesce(Property.apartment, "")).like(term),
                )
            )
            matching_garages = self.db.query(Garage.id).filter(
                or_(
                    func.lower(func.coalesce(Garage.number, "")).like(term),
                    Garage.property_id.in_(matching_properties),
                    func.lower(literal("garage ") + func.coalesce(Garage.number, "")).like(term),
                    func.lower(literal("cochera ") + func.coalesce(Garage.number, "")).like(term),
                )
            )
            query = query.filter(
                or_(
                    func.lower(func.coalesce(PropertySale.buyer_name, "")).like(term),
                    PropertySale.property_id.in_(matching_properties),
                    PropertySale.garage_id.in_(matching_garages),
                )
            )

        if sale_status and sale_status.strip():
            query = query.filter(func.upper(PropertySale.status) == sale_status.strip().upper())

        managing = (keep_managing or "").strip().lower()
        if managing in ("yes", "true", "1"):
            query = query.filter(PropertySale.keep_managing.is_(True))
        elif managing in ("no", "false", "0"):
            query = query.filter(PropertySale.keep_managing.is_(False))

        if month and month.strip():
            year_s, month_s = month.strip().split("-", 1)
            year_n, month_n = int(year_s), int(month_s)
            due_in_month = (
                self.db.query(PropertySalePayment.sale_id)
                .filter(
                    extract("year", PropertySalePayment.due_date) == year_n,
                    extract("month", PropertySalePayment.due_date) == month_n,
                )
            )
            query = query.filter(
                or_(
                    and_(
                        extract("year", PropertySale.sale_date) == year_n,
                        extract("month", PropertySale.sale_date) == month_n,
                    ),
                    PropertySale.id.in_(due_in_month),
                )
            )

        collect_key = (collect or "").strip().lower()
        if collect_key == "pending":
            query = query.filter(func.upper(PropertySale.status) != "PAGADA")
        elif collect_key == "overdue":
            overdue_ids = (
                self.db.query(PropertySalePayment.sale_id)
                .filter(
                    self._unpaid_installment_filter(),
                    PropertySalePayment.due_date < date.today(),
                )
                .distinct()
            )
            query = query.filter(PropertySale.id.in_(overdue_ids))

        total = query.count()
        items = (
            query.options(
                joinedload(PropertySale.property),
                joinedload(PropertySale.garage).joinedload(Garage.property),
                joinedload(PropertySale.seller),
                joinedload(PropertySale.buyer),
                joinedload(PropertySale.installments),
            )
            .order_by(PropertySale.sale_date.desc(), PropertySale.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        for sale in items:
            self._sync_sale_history(sale)
        if items:
            self.db.commit()
        pages = ceil(total / page_size) if page_size and total else 0
        summary = self.collection_summary()
        return PaginatedSalesResponse(
            items=[self._to_response(s, include_payments=False) for s in items],
            total=total,
            page=page,
            page_size=page_size,
            pages=pages,
            pending_sales=summary["pending_sales"],
            pending_installments=summary["pending_installments"],
            overdue_installments=summary["overdue_installments"],
        )

    def get_sale(self, sale_id: int) -> PropertySaleResponse:
        return self._to_response(self._load_sale(sale_id))

    def _sync_sale_total_from_installments(self, sale: PropertySale) -> None:
        total = _round2(sum(_round2(inst.amount) for inst in sale.installments or []))
        sale.total_amount = total
        self._refresh_sale_status(sale)

    def _sale_history_rows(self, sale: PropertySale) -> list:
        return (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.sale_id == sale.id)
            .all()
        )

    def _history_rows_for_installment(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        rows: Optional[list] = None,
    ) -> list:
        due = inst.due_date
        kind = _normalize_kind(getattr(inst, "kind", None))
        source = rows if rows is not None else self._sale_history_rows(sale)
        matched = []
        for row in source:
            notes = row.notes or ""
            if kind == "adelanto":
                if row.period_due_date == due and "Adelanto pactado" in notes:
                    matched.append(row)
                continue
            if "Adelanto pactado" in notes:
                continue
            if due and row.period_due_date == due:
                matched.append(row)
        return matched

    def _rewrite_installment_due_history(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        old_due: Optional[date],
        new_due: date,
        kind: str,
    ) -> None:
        if not old_due or old_due == new_due:
            return
        old_iso = old_due.isoformat()
        new_iso = new_due.isoformat()
        cuota_marker = f"Cuota vto {old_iso}"
        rows = (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.sale_id == sale.id)
            .all()
        )
        for row in rows:
            notes = row.notes or ""
            if kind == "adelanto":
                if row.period_due_date == old_due and "Adelanto pactado" in notes:
                    row.period_due_date = new_due
                    row.period_end_date = new_due
                continue
            if cuota_marker not in notes and row.period_due_date != old_due:
                continue
            if cuota_marker in notes:
                row.notes = notes.replace(cuota_marker, f"Cuota vto {new_iso}")
            if row.period_due_date == old_due and "Adelanto pactado" not in notes:
                row.period_due_date = new_due
                row.period_end_date = new_due
        if inst.notes:
            inst.notes = inst.notes.replace(cuota_marker, f"Cuota vto {new_iso}")

    def _apply_payment_correction(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        amount_paid: Optional[float],
        paid_at: Optional[date],
    ) -> bool:
        changed = False
        if amount_paid is not None:
            new_paid = _round2(amount_paid)
            if new_paid < 0:
                raise HTTPException(status_code=400, detail="Lo cobrado no puede ser negativo.")
            if new_paid <= 0.009:
                if _round2(inst.amount_paid or 0) > 0.009:
                    self._clear_installment_payment(sale, inst)
                    changed = True
                return changed

            # El monto de la cuota no se toca: puede pagarse de más y el recibo
            # muestra lo cobrado en ese pago.

            old_paid = _round2(inst.amount_paid or 0)
            if abs(new_paid - old_paid) > 0.0001:
                inst.amount_paid = new_paid
                changed = True

            rows = self._history_rows_for_installment(sale, inst)
            effective_date = paid_at or inst.paid_at or inst.due_date or date.today()
            if not rows:
                method = (inst.method or "transferencia").strip().lower() or "transferencia"
                receiver = normalize_received_by(inst.received_by or "DUENO")
                inst.paid_at = effective_date
                inst.method = method
                inst.received_by = receiver
                self._record_history(
                    sale, inst, new_paid, effective_date, method, receiver, None
                )
                changed = True
            else:
                rows_sorted = sorted(rows, key=lambda r: r.id or 0)
                primary = rows_sorted[0]
                for extra in rows_sorted[1:]:
                    self.db.delete(extra)
                if abs(_round2(primary.amount) - new_paid) > 0.0001:
                    primary.amount = new_paid
                    changed = True
                if paid_at is not None and primary.date != paid_at:
                    primary.date = paid_at
                    if primary.remitted_to_owner:
                        primary.remitted_at = paid_at
                    changed = True
                if not inst.paid_at or (paid_at is not None and inst.paid_at != paid_at):
                    inst.paid_at = effective_date
                    changed = True
                if new_paid + 0.009 >= _round2(inst.amount or 0):
                    inst.paid_at = effective_date

        elif paid_at is not None:
            if _round2(inst.amount_paid or 0) <= 0.009:
                raise HTTPException(
                    status_code=400,
                    detail="No hay cobro para cambiar la fecha.",
                )
            if inst.paid_at != paid_at:
                inst.paid_at = paid_at
                changed = True
            for row in self._history_rows_for_installment(sale, inst):
                if row.date != paid_at:
                    row.date = paid_at
                    if row.remitted_to_owner:
                        row.remitted_at = paid_at
                    changed = True

        return changed

    def update_installment_due_date(
        self,
        sale_id: int,
        installment_id: int,
        due_date: Optional[date] = None,
        amount: Optional[float] = None,
        amount_paid: Optional[float] = None,
        paid_at: Optional[date] = None,
        move_to_end: bool = False,
        reset_payment: bool = False,
        kind: Optional[str] = None,
    ) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        inst = next((i for i in sale.installments if i.id == installment_id), None)
        if not inst:
            raise HTTPException(status_code=404, detail="Cuota no encontrada")

        changed = False
        if move_to_end:
            others = [
                other.due_date
                for other in sale.installments
                if other.id != inst.id
                and _normalize_kind(getattr(other, "kind", None)) != "adelanto"
                and other.due_date
            ]
            if not others:
                raise HTTPException(
                    status_code=400,
                    detail="No hay otra cuota para ubicarla al final.",
                )
            due_date = max(others) + relativedelta(months=1)
            reset_payment = True

        current_kind = _normalize_kind(getattr(inst, "kind", None))
        if kind is not None:
            new_kind = _normalize_kind(kind)
            if new_kind != current_kind:
                inst.kind = new_kind
                if new_kind == "adelanto" and not inst.notes:
                    inst.notes = "Adelanto pactado"
                current_kind = new_kind
                changed = True

        if amount_paid is not None or paid_at is not None:
            if self._apply_payment_correction(sale, inst, amount_paid, paid_at):
                changed = True

        if amount is not None:
            new_amount = _round2(amount)
            if new_amount <= 0:
                raise HTTPException(status_code=400, detail="El monto tiene que ser mayor a 0")
            # Puede ser menor a lo pagado: la cuota pactada y lo cobrado son cosas distintas.
            if abs(new_amount - _round2(inst.amount)) > 0.0001:
                inst.amount = new_amount
                changed = True

        if due_date is not None:
            old = inst.due_date
            date_changed = due_date != old
            if date_changed:
                self._rewrite_installment_due_history(
                    sale, inst, old, due_date, current_kind
                )
                inst.due_date = due_date
                changed = True
        elif (
            not move_to_end
            and amount is None
            and amount_paid is None
            and paid_at is None
            and kind is None
            and not reset_payment
        ):
            raise HTTPException(status_code=400, detail="Indicá el vencimiento o el monto")

        if reset_payment and current_kind != "adelanto":
            self._clear_installment_payment(sale, inst)
            changed = True

        if not changed and not reset_payment:
            return self._to_response(sale)

        try:
            self._sync_sale_total_from_installments(sale)
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"No se pudo actualizar la cuota: {e}",
            )
        return self._to_response(self._load_sale(sale.id))

    def shift_installment_due_dates(
        self, sale_id: int, months: int
    ) -> PropertySaleResponse:
        if months not in (-1, 1):
            raise HTTPException(
                status_code=400,
                detail="Solo se puede correr un mes atrás o adelante.",
            )
        sale = self._load_sale(sale_id)
        targets = [
            inst
            for inst in sale.installments
            if _normalize_kind(getattr(inst, "kind", None)) != "adelanto" and inst.due_date
        ]
        if not targets:
            raise HTTPException(
                status_code=400,
                detail="No hay cuotas para correr (el adelanto no se mueve).",
            )
        for inst in targets:
            old = inst.due_date
            new_due = old + relativedelta(months=months)
            self._rewrite_installment_due_history(sale, inst, old, new_due, "cuota")
            inst.due_date = new_due
        try:
            self._sync_sale_total_from_installments(sale)
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"No se pudo correr el plan: {e}",
            )
        return self._to_response(self._load_sale(sale.id))

    def add_installment(
        self,
        sale_id: int,
        *,
        due_date: date,
        amount: float,
        kind: Optional[str] = "cuota",
        paid: bool = False,
        payment_method: str = "transferencia",
        received_by: Optional[str] = "DUENO",
    ) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        new_amount = _round2(amount)
        if new_amount <= 0:
            raise HTTPException(status_code=400, detail="El monto tiene que ser mayor a 0")
        row_kind = _normalize_kind(kind)
        inst = PropertySalePayment(
            sale_id=sale.id,
            due_date=due_date,
            amount=new_amount,
            amount_paid=0.0,
            kind=row_kind,
            notes="Adelanto pactado" if row_kind == "adelanto" else None,
        )
        self.db.add(inst)
        self.db.flush()
        if paid:
            method = (payment_method or "transferencia").strip().lower() or "transferencia"
            receiver = normalize_received_by(received_by)
            inst.amount_paid = new_amount
            inst.paid_at = due_date
            inst.method = method
            inst.received_by = receiver
            self._record_history(sale, inst, new_amount, due_date, method, receiver, sale.notes)
        try:
            self.db.refresh(sale)
            self._sync_sale_total_from_installments(sale)
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"No se pudo agregar la cuota: {e}",
            )
        return self._to_response(self._load_sale(sale.id))

    def delete_installment(self, sale_id: int, installment_id: int) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        inst = next((i for i in sale.installments if i.id == installment_id), None)
        if not inst:
            raise HTTPException(status_code=404, detail="Cuota no encontrada")
        if len(sale.installments) <= 1:
            raise HTTPException(
                status_code=400,
                detail="La venta tiene que quedar con al menos una cuota.",
            )
        paid = _round2(inst.amount_paid or 0)
        if paid > 0.009:
            raise HTTPException(
                status_code=400,
                detail="No se puede borrar una cuota con cobros. Primero dejala pendiente.",
            )
        self.db.delete(inst)
        try:
            self.db.flush()
            self.db.refresh(sale)
            self._sync_sale_total_from_installments(sale)
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"No se pudo borrar la cuota: {e}",
            )
        return self._to_response(self._load_sale(sale.id))

    def _clear_installment_payment(self, sale: PropertySale, inst: PropertySalePayment) -> None:
        for row in self._history_rows_for_installment(sale, inst):
            self.db.delete(row)
        inst.amount_paid = 0.0
        inst.paid_at = None
        inst.method = None
        inst.received_by = None

    def _credit_installment(
        self,
        sale: PropertySale,
        inst: PropertySalePayment,
        amount: float,
        paid_at: date,
        method: str,
        receiver: str,
        notes: Optional[str],
    ) -> None:
        inst.amount_paid = _round2((inst.amount_paid or 0) + amount)
        if inst.amount_paid + 0.009 >= (inst.amount or 0):
            inst.paid_at = paid_at
        inst.method = method
        inst.received_by = receiver
        if notes:
            inst.notes = notes
        self._record_history(sale, inst, amount, paid_at, method, receiver, notes)

    def collect_installment(
        self, sale_id: int, installment_id: int, data: CollectSalePaymentDTO
    ) -> PropertySaleResponse:
        sale = self._load_sale(sale_id)
        inst = next((i for i in sale.installments if i.id == installment_id), None)
        if not inst:
            raise HTTPException(status_code=404, detail="Cuota no encontrada")
        remaining = _installment_remaining(inst)
        if remaining <= 0.009:
            raise HTTPException(status_code=400, detail="Esa cuota ya está cobrada")
        amount = _round2(data.amount if data.amount is not None else remaining)
        extra = _round2(amount - remaining)
        reason = (data.overpay_reason or "").strip().lower() or None
        extra_note = (data.overpay_note or "").strip()
        if extra > 0.009 and reason not in ("adelanto", "otro"):
            raise HTTPException(
                status_code=400,
                detail="El monto supera el saldo. Indicá si es adelanto u otro motivo.",
            )
        if reason == "otro" and extra > 0.009 and not extra_note:
            raise HTTPException(
                status_code=400,
                detail="Si no es adelanto, especificá por qué se pagó de más.",
            )
        paid_at = data.paid_at or date.today()
        method = (data.method or "transferencia").strip().lower() or "transferencia"
        receiver = normalize_received_by(data.received_by)

        if extra > 0.009 and reason == "adelanto":
            later = [
                other
                for other in sorted(sale.installments, key=_installment_sort_key)
                if other.id != inst.id and _installment_remaining(other) > 0.009
            ]
            later_remaining = _round2(sum(_installment_remaining(other) for other in later))
            if not later or extra > later_remaining + 0.009:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "No hay cuotas siguientes con saldo suficiente para el adelanto. "
                        "Elegí Otro o Cancelar."
                    ),
                )
            current_note = (
                data.notes
                or f"Pago de la cuota. Incluye adelanto de ${extra:,.2f} a las siguientes."
            )
            if remaining > 0.009:
                self._credit_installment(
                    sale, inst, remaining, paid_at, method, receiver, current_note
                )
            leftover = extra
            source = inst.due_date.isoformat()
            for nxt in later:
                if leftover <= 0.009:
                    break
                take = min(leftover, _installment_remaining(nxt))
                self._credit_installment(
                    sale,
                    nxt,
                    take,
                    paid_at,
                    method,
                    receiver,
                    f"Adelanto. Sobra de la cuota vto {source}.",
                )
                leftover = _round2(leftover - take)
        else:
            note = data.notes
            if extra > 0.009 and reason == "otro":
                note = f"Pago de más (${extra:,.2f}): {extra_note}"
                if data.notes:
                    note = f"{data.notes}. {note}"
            self._credit_installment(sale, inst, amount, paid_at, method, receiver, note)

        self._refresh_sale_status(sale)
        self.db.commit()
        return self._to_response(self._load_sale(sale.id))
