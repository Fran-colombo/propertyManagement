from datetime import date
from typing import List, Optional
import calendar
from dateutil.relativedelta import relativedelta
from sqlalchemy.orm import Session
from fastapi import HTTPException, status
from models.contract_history import ContractHistory
from schemas.contract_periodDTO import ContractPeriodResponse
from models.contract import RentalContract
from models.contract_period import ContractPeriod
from models.property import Garage, Property, RealAgency
from models.person import Tenant
from schemas.contractDTO import ContractResponse, CreateContractDTO, TgiSyncResult, UpdateContractDTO
from schemas.enums.enums import AdjustmentFrequencyEnum, PaymentStatusEnum, CurrencyEnum, IndexTypeEnum
from utils.proration import (
    is_partial_month,
    period_due_date,
    period_rent,
    period_tax_total,
    period_total,
    proration_note,
    prorate,
)
from utils.contract_display import property_display_label, contract_owner, contract_location_label
from services.siat_tgi_service import (
    SiatError,
    assigned_months_from_details,
    build_tgi_charge,
    clean_tgi_account,
    clean_tgi_code,
    dump_tgi_detail,
    fetch_siat_installments,
    overdue_months,
    parse_tgi_detail,
)
from services.ipc_service import (
    get_ipc_for_date,
    get_ipc_series,
    ipc_on_or_before,
    variation_percent,
    IpcServiceError,
)


class RentalContractService:
    def __init__(self, db: Session):
        self.db = db

    def _resolve_base_index(self, contract_data: CreateContractDTO) -> Optional[float]:
        """For IPC contracts, use provided base or fetch from official API."""
        if contract_data.currency == CurrencyEnum.DOLARES:
            return None
        index_type = contract_data.index_type
        index_val = getattr(index_type, "value", index_type) if index_type else None
        if index_val != IndexTypeEnum.IPC.value:
            return contract_data.base_index_value

        if contract_data.base_index_value is not None:
            return float(contract_data.base_index_value)

        try:
            ipc = get_ipc_for_date(contract_data.start_date)
            return float(ipc["value"])
        except IpcServiceError:
            return None

    def _history_tenant_name(self, contract: RentalContract) -> Optional[str]:
        if contract.tenant and contract.tenant.name:
            return contract.tenant.name
        if not contract.tenant_id:
            return None
        tenant = self.db.query(Tenant).filter(Tenant.id == contract.tenant_id).first()
        return tenant.name if tenant else None

    def _active_lease_on_property(self, property_id: int):
        """A unit can have many historical contracts; only status=1 is currently rented."""
        return (
            self.db.query(RentalContract)
            .filter(
                RentalContract.property_id == property_id,
                RentalContract.status == 1,
            )
            .first()
        )

    def create_contract(self, contract_data: CreateContractDTO) -> ContractResponse:
        if contract_data.end_date <= contract_data.start_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="La fecha de fin debe ser posterior a la de inicio"
            )

        if not contract_data.property_id and not contract_data.garage_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debés indicar una propiedad y/o un garage"
            )

        # Garage-only rental (can be linked to a property but rented separately)
        if contract_data.garage_id and not contract_data.property_id:
            return self._create_garage_only_contract(contract_data)

        if self._active_lease_on_property(contract_data.property_id):
            raise HTTPException(
                status_code=400,
                detail="La propiedad ya tiene un contrato vigente. Registrá la baja de ese contrato para cargar uno nuevo.",
            )

        try:
            contract_dict = contract_data.dict(exclude_unset=True)
            contract_dict.pop("mark_past_as_paid", None)
            current_index_value = contract_dict.pop("current_index_value", None)
            historical_rents = contract_dict.pop("historical_rents", None)
            if "tgi_account" in contract_dict:
                contract_dict["tgi_account"] = clean_tgi_account(contract_dict.get("tgi_account"))
            if "tgi_code" in contract_dict:
                contract_dict["tgi_code"] = clean_tgi_code(contract_dict.get("tgi_code"))
            garage = self._handle_garage_assignment(contract_dict)

            property_obj = self.db.query(Property).filter_by(id=contract_dict["property_id"]).first()
            if not property_obj:
                raise HTTPException(status_code=404, detail="Propiedad no encontrada")

            base_index = self._resolve_base_index(contract_data)
            contract_dict["base_index_value"] = base_index
            if base_index is not None:
                contract_dict["last_index_value"] = base_index

            contract = RentalContract(**contract_dict)

            if garage:
                contract.garage = garage
                contract.includes_garage = True
                contract.garage_id = garage.id

            self.db.add(contract)
            self.db.flush()
            self._assign_payment_code(contract)
            self._store_tgi_credentials(contract, contract.tgi_account, contract.tgi_code)
            self._validate_tgi(contract)

            self._generate_contract_periods(contract)
            if historical_rents:
                self._apply_historical_rents(contract, historical_rents, sync_payments=False)
            else:
                self._catch_up_ipc_adjustments(contract, current_index_value=current_index_value)
            self._apply_service_amounts(contract)
            if getattr(contract_data, "mark_past_as_paid", False):
                self._mark_past_periods_paid(contract)

            self.db.refresh(contract)
            tenant_name = self._history_tenant_name(contract)
            all_contract = ContractHistory(
                rental_contract_id=contract.id,
                property_id=contract.property_id,
                property_address=property_display_label(property_obj),
                tenant_id=contract.tenant_id,
                tenant_name=tenant_name,
                start_date=contract.start_date,
                end_date=contract.end_date
            )

            self.db.add(all_contract)
            self.db.commit()

            return ContractResponse.from_orm(contract)

        except HTTPException:
            self.db.rollback()
            raise
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Error al crear el contrato: {str(e)}"
            )

    def _create_garage_only_contract(self, contract_data: CreateContractDTO) -> ContractResponse:
        garage = self.db.query(Garage).filter(Garage.id == contract_data.garage_id).first()
        if not garage:
            raise HTTPException(status_code=404, detail="Garage no encontrado")
        if garage.rental_contract is not None and garage.rental_contract.status == 1:
            raise HTTPException(status_code=400, detail="El garage ya está alquilado")

        try:
            base_index = self._resolve_base_index(contract_data)
            contract = RentalContract(
                property_id=None,
                garage_id=garage.id,
                tenant_id=contract_data.tenant_id,
                start_date=contract_data.start_date,
                end_date=contract_data.end_date,
                currency=contract_data.currency,
                base_rent=contract_data.base_rent,
                real_agency_id=contract_data.real_agency_id,
                index_type=contract_data.index_type,
                frequency_adjustment=contract_data.frequency_adjustment,
                base_index_value=base_index,
                last_index_value=base_index,
                includes_garage=True,
                fire_insurance=contract_data.fire_insurance,
                pays_api=contract_data.pays_api,
                pays_tgi=contract_data.pays_tgi,
                pays_epe=contract_data.pays_epe,
                epe_amount=contract_data.epe_amount,
                tgi_amount=contract_data.tgi_amount,
                tgi_account=clean_tgi_account(contract_data.tgi_account),
                tgi_code=clean_tgi_code(contract_data.tgi_code),
                tgi_mode=(contract_data.tgi_mode or None),
                tgi_debt_plan=contract_data.tgi_debt_plan,
                api_amount=contract_data.api_amount,
                fire_insurance_amount=contract_data.fire_insurance_amount,
                notes=contract_data.notes,
                status=1,
            )
            contract.garage = garage
            self.db.add(contract)
            self.db.flush()
            self._assign_payment_code(contract)
            self._store_tgi_credentials(contract, contract.tgi_account, contract.tgi_code)
            self._validate_tgi(contract)
            self._generate_contract_periods(contract)
            historical_rents = getattr(contract_data, "historical_rents", None)
            if historical_rents:
                self._apply_historical_rents(contract, historical_rents, sync_payments=False)
            else:
                self._catch_up_ipc_adjustments(
                    contract,
                    current_index_value=contract_data.current_index_value,
                )
            self._apply_service_amounts(contract)
            if getattr(contract_data, "mark_past_as_paid", False):
                self._mark_past_periods_paid(contract)
            self.db.refresh(contract)

            address = f"Garage N° {garage.number}"
            if garage.property:
                address = f"{address} ({property_display_label(garage.property)})"

            self.db.add(ContractHistory(
                rental_contract_id=contract.id,
                property_id=garage.property_id,
                property_address=address,
                tenant_id=contract.tenant_id,
                tenant_name=self._history_tenant_name(contract),
                start_date=contract.start_date,
                end_date=contract.end_date,
            ))
            self.db.commit()
            return ContractResponse.from_orm(contract)
        except HTTPException:
            self.db.rollback()
            raise
        except Exception as e:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Error al crear el contrato de garage: {str(e)}"
            )

    def _handle_garage_assignment(self, contract_data: dict):
        """Asigna garage al contrato de propiedad. El garage puede estar ligado a la propiedad u otro, si está libre."""
        if not contract_data.get('includes_garage'):
            return None

        garage_id = contract_data.get('garage_id')

        if garage_id:
            garage = self.db.query(Garage).filter(Garage.id == garage_id).first()
            if not garage:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="El garage seleccionado no existe"
                )
            if garage.rental_contract is not None and garage.rental_contract.status == 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="El garage ya está alquilado"
                )
        else:
            property_id = contract_data.get('property_id')
            candidates = (
                self.db.query(Garage)
                .filter(Garage.property_id == property_id)
                .all()
            )
            garage = next(
                (
                    g
                    for g in candidates
                    if not g.rental_contract or g.rental_contract.status != 1
                ),
                None,
            )

            if not garage:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No hay garages disponibles para esta propiedad"
                )

        return garage

    def _assign_payment_code(self, contract) -> None:
        if not getattr(contract, "payment_code", None) and contract.id:
            contract.payment_code = f"ALQ-{contract.id}"

    def _generate_contract_periods(self, contract):
        """One calendar month per period. First/last month is prorated if it is not a full month."""
        periods = []
        current_start = contract.start_date
        full_rent = contract.base_rent

        while current_start <= contract.end_date:
            last_day = calendar.monthrange(current_start.year, current_start.month)[1]
            month_end = date(current_start.year, current_start.month, last_day)
            current_end = min(month_end, contract.end_date)
            prorated = is_partial_month(current_start, current_end)
            period_amount = prorate(full_rent, current_start, current_end) if prorated else full_rent

            period = ContractPeriod(
                contract_id=contract.id,
                start_date=current_start,
                end_date=current_end,
                due_date=period_due_date(current_start, current_end),
                base_rent=full_rent,
                indexed_amount=full_rent,
                total_amount=period_amount,
                index_id=None,
                applied_index_value=None,
                payment_status=PaymentStatusEnum.PENDIENTE,
                is_prorated=prorated,
                proration_note=proration_note(current_start, current_end) if prorated else None,
            )
            periods.append(period)
            current_start = current_end + relativedelta(days=1)

        self.db.add_all(periods)
        self.db.commit()
        return periods

    def _apply_service_amounts(
        self, contract: RentalContract, *, unpaid_only: bool = False
    ) -> None:
        """Seed extras on create; on update only turn off unpaid months. Totals = rent + extras."""
        periods = (
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.contract_id == contract.id)
            .all()
        )
        variable_tgi = self._tgi_is_variable(contract)
        for period in periods:
            if unpaid_only and period.payment_status == PaymentStatusEnum.PAGADO:
                continue
            if not contract.pays_epe:
                period.epe_amount = 0
            elif not unpaid_only:
                period.epe_amount = contract.epe_amount or 0
            if not contract.pays_tgi:
                period.tgi_amount = 0
                period.tgi_detail = None
            elif variable_tgi:
                # El monto del SIAT se escribe al consultar, no se copia un fijo.
                pass
            elif not unpaid_only:
                # Valor inicial al crear el contrato. Después cada mes se edita solo.
                period.tgi_amount = contract.tgi_amount or 0
                period.tgi_detail = None
            if not contract.pays_api:
                period.api_amount = 0
            elif not unpaid_only:
                period.api_amount = contract.api_amount or 0
            if not contract.fire_insurance:
                period.fire_proof_amount = 0
            elif not unpaid_only:
                period.fire_proof_amount = contract.fire_insurance_amount or 0
            rent_base = (
                period.indexed_amount
                if period.indexed_amount is not None
                else period.base_rent
            )
            period.total_amount = period_total(period, rent_base)
        self.db.commit()

    def _tgi_is_variable(self, contract: RentalContract) -> bool:
        mode = str(getattr(contract, "tgi_mode", None) or "").strip().lower()
        return bool(getattr(contract, "pays_tgi", False) and mode == "siat")

    def _period_tgi_locked(self, period: ContractPeriod) -> bool:
        detail = parse_tgi_detail(getattr(period, "tgi_detail", None))
        if not detail or detail.get("manual"):
            return False
        return bool(detail.get("current") or detail.get("catchup"))

    def _tgi_property(self, contract: RentalContract) -> Optional[Property]:
        prop = getattr(contract, "property", None)
        if prop is None and getattr(contract, "property_id", None):
            prop = self.db.query(Property).filter(Property.id == contract.property_id).first()
        if prop is None and getattr(contract, "garage_id", None):
            garage = getattr(contract, "garage", None)
            if garage is None:
                garage = self.db.query(Garage).filter(Garage.id == contract.garage_id).first()
            prop = getattr(garage, "property", None) if garage is not None else None
        return prop

    def _property_tgi_credentials(self, contract: RentalContract) -> tuple:
        prop = self._tgi_property(contract)
        account = clean_tgi_account(getattr(prop, "tgi_account", None)) if prop is not None else None
        code = clean_tgi_code(getattr(prop, "tgi_code", None)) if prop is not None else None
        return (
            account or clean_tgi_account(getattr(contract, "tgi_account", None)),
            code or clean_tgi_code(getattr(contract, "tgi_code", None)),
        )

    def _store_tgi_credentials(self, contract: RentalContract, account, code) -> None:
        account = clean_tgi_account(account)
        code = clean_tgi_code(code)
        if not account and not code:
            return
        prop = self._tgi_property(contract)
        target = prop if prop is not None else contract
        if account:
            target.tgi_account = account
        if code:
            target.tgi_code = code

    def _validate_tgi(self, contract: RentalContract) -> None:
        if not contract.pays_tgi:
            contract.tgi_mode = None
            return
        mode = str(contract.tgi_mode or "").strip().lower()
        if mode not in ("manual", "siat"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Indicá si el TGI se carga a mano o desde el SIAT.",
            )
        contract.tgi_mode = mode
        if mode == "manual":
            contract.tgi_debt_plan = None
            return
        account, code = self._property_tgi_credentials(contract)
        if not account or not code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Para traer el TGI del SIAT falta la cuenta o el código de gestión. Completalos en el contrato o elegí Manual.",
            )

    def _attach_tgi_sync(self, response: ContractResponse, result: Optional[TgiSyncResult]) -> ContractResponse:
        if result is None:
            return response
        response.tgi_sync_error = result.tgi_sync_error
        response.needs_debt_plan = bool(result.needs_debt_plan)
        response.overdue_periods = result.overdue_periods
        return response

    def _try_sync_tgi(self, contract: RentalContract) -> Optional[TgiSyncResult]:
        if not self._tgi_is_variable(contract):
            return None
        try:
            return self.sync_contract_tgi(contract.id)
        except HTTPException as exc:
            detail = exc.detail
            message = detail if isinstance(detail, str) else str(detail)
            return TgiSyncResult(tgi_sync_error=message)
        except Exception as exc:
            return TgiSyncResult(
                tgi_sync_error=f"No se pudo consultar el TGI en el SIAT: {exc}"
            )

    def _choose_tgi_period(self, periods: List[ContractPeriod], today: date) -> Optional[ContractPeriod]:
        open_periods = [
            period
            for period in periods
            if self._status_value(period.payment_status)
            not in (
                PaymentStatusEnum.PAGADO.value,
                PaymentStatusEnum.CONTRATO_TERMINADO.value,
            )
        ]
        if not open_periods:
            return None
        containing = [
            period
            for period in open_periods
            if period.start_date and period.end_date and period.start_date <= today <= period.end_date
        ]
        if containing:
            return sorted(containing, key=lambda period: period.start_date)[0]

        def distance(period: ContractPeriod) -> int:
            if period.start_date and period.start_date > today:
                return (period.start_date - today).days
            if period.end_date and period.end_date < today:
                return (today - period.end_date).days
            return 0

        return min(open_periods, key=lambda period: (distance(period), period.start_date or today))

    def sync_contract_tgi(self, contract_id: int, debt_plan: Optional[str] = None) -> TgiSyncResult:
        contract = self.get_contract(contract_id)
        if not contract.pays_tgi or str(contract.tgi_mode or "").strip().lower() != "siat":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este contrato no trae el TGI desde el SIAT.",
            )
        if debt_plan:
            plan = str(debt_plan).strip().lower()
            if plan not in ("two_installments", "proportional"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="El plan de deuda TGI no es válido.",
                )
            contract.tgi_debt_plan = plan
            self.db.commit()
        account, code = self._property_tgi_credentials(contract)
        if not account or not code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Falta la cuenta o el código de gestión del TGI. Completalos en Editar contrato.",
            )
        periods = (
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.contract_id == contract.id)
            .order_by(ContractPeriod.start_date.asc())
            .all()
        )
        target = self._choose_tgi_period(periods, date.today())
        if not target or not (target.start_date or target.due_date):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No hay un mes impago para cargar el TGI.",
            )
        try:
            installments = fetch_siat_installments(account, code)
        except SiatError as exc:
            return TgiSyncResult(tgi_sync_error=str(exc))
        except Exception as exc:
            return TgiSyncResult(
                tgi_sync_error=f"No se pudo consultar el TGI en el SIAT: {exc}"
            )

        own = parse_tgi_detail(target.tgi_detail)
        locked_catchup = None
        locked_current = None
        if own and not own.get("manual"):
            locked_catchup = own.get("catchup")
            locked_current = own.get("current")
        assigned = assigned_months_from_details(
            parse_tgi_detail(period.tgi_detail)
            for period in periods
            if period.id != target.id
        )
        anchor = target.start_date or target.due_date
        current_month = f"{anchor.year:04d}-{anchor.month:02d}"
        late = overdue_months(installments, current_month)
        plan = str(contract.tgi_debt_plan or "").strip().lower()
        if not late:
            plan = ""
            contract.tgi_debt_plan = None
        if late and plan not in ("two_installments", "proportional"):
            return TgiSyncResult(
                needs_debt_plan=True,
                overdue_periods=late,
            )
        charge = build_tgi_charge(
            installments,
            current_month,
            assigned=assigned,
            locked_catchup=locked_catchup,
            locked_current=locked_current,
            skip_catchup=plan == "proportional",
        )
        if plan == "proportional" and late:
            charge["note"] = (
                "Hay deuda atrasada. El reparto proporcional todavía no está definido; "
                "por ahora se carga solo el TGI del mes."
            )
            charge["debt_plan"] = "proportional"
        for period in periods:
            if period.id == target.id:
                continue
            status_name = self._status_value(period.payment_status)
            if status_name in (
                PaymentStatusEnum.PAGADO.value,
                PaymentStatusEnum.CONTRATO_TERMINADO.value,
            ):
                continue
            if not self._period_tgi_locked(period):
                period.tgi_amount = 0
                period.tgi_detail = None
                rent_base = (
                    period.indexed_amount
                    if period.indexed_amount is not None
                    else period.base_rent
                )
                period.total_amount = period_total(period, rent_base)
        target.tgi_amount = charge["total"]
        target.tgi_detail = dump_tgi_detail(charge)
        rent_base = target.indexed_amount if target.indexed_amount is not None else target.base_rent
        target.total_amount = period_total(target, rent_base)
        self.db.commit()
        self.db.refresh(target)
        note = charge.get("note")
        return TgiSyncResult(
            period_id=target.id,
            tgi_amount=target.tgi_amount,
            tgi_detail=charge,
            note=note,
            tgi_debt_plan=plan or None,
        )

    def _status_value(self, status) -> str:
        return status.value if hasattr(status, "value") else str(status or "")

    def _is_historical_method(self, method) -> bool:
        return str(method or "").strip().lower() == "carga_inicial"

    def _is_exchange_method(self, method) -> bool:
        return str(method or "").strip().lower() == "intercambio"

    def _period_has_real_cash_ledger(self, period: ContractPeriod) -> bool:
        from models.transactions import Transaction

        txs = (
            self.db.query(Transaction)
            .filter(Transaction.period_id == period.id)
            .all()
        )
        for tx in txs:
            method = str(tx.method or "").strip().lower()
            if method in ("transferencia", "efectivo", "cheque") and (tx.amount or 0) > 0:
                return True
        return False

    def _normalize_historical_rents(self, tiers) -> List[tuple]:
        rows = []
        for tier in tiers or []:
            if hasattr(tier, "from_date"):
                from_date = tier.from_date
                amount = tier.indexed_amount
            elif isinstance(tier, dict):
                from_date = tier.get("from_date")
                amount = tier.get("indexed_amount")
            else:
                continue
            if isinstance(from_date, str):
                from_date = date.fromisoformat(from_date[:10])
            try:
                amount = round(float(amount), 2)
            except (TypeError, ValueError):
                continue
            if from_date and amount > 0:
                rows.append((from_date, amount))
        rows.sort(key=lambda row: (row[0].year, row[0].month, row[0].day))
        deduped = []
        for from_date, amount in rows:
            key = (from_date.year, from_date.month)
            if deduped and (deduped[-1][0].year, deduped[-1][0].month) == key:
                deduped[-1] = (from_date, amount)
            else:
                deduped.append((from_date, amount))
        return deduped

    def _rent_from_tiers(self, tiers: List[tuple], period_start: date) -> Optional[float]:
        chosen = None
        period_key = (period_start.year, period_start.month)
        for from_date, amount in tiers:
            if (from_date.year, from_date.month) <= period_key:
                chosen = amount
            else:
                break
        return chosen

    def _keep_exchange_covered(self, period: ContractPeriod, total: float) -> None:
        """A barter covers the month. A later rent edit stays covered and is not cash."""
        from models.transactions import Transaction
        from models.transaction_history import TransactionHistory

        period.amount_paid = total
        period.payment_status = PaymentStatusEnum.PAGADO
        period.payment_method = "intercambio"
        txs = (
            self.db.query(Transaction)
            .filter(Transaction.period_id == period.id)
            .all()
        )
        positives = [
            tx
            for tx in txs
            if (tx.amount or 0) > 0
            and str(tx.method or "").strip().lower() == "intercambio"
        ]
        if len(positives) == 1:
            positives[0].amount = total
            positives[0].remaining_amount = 0
        hists = (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.period_id == period.id)
            .all()
        )
        hist_pos = [
            hist
            for hist in hists
            if (hist.amount or 0) > 0
            and str(hist.method or "").strip().lower() == "intercambio"
        ]
        if len(hist_pos) == 1:
            hist_pos[0].amount = total
        for hist in hists:
            hist.period_total_amount = total
            hist.period_amount_paid = total
            hist.period_payment_status = PaymentStatusEnum.PAGADO.value

    def _sync_period_payment_after_rent_change(self, period: ContractPeriod) -> None:
        """Keep PAGADO/carga_inicial in sync without creating new transfers."""
        from models.transactions import Transaction
        from models.transaction_history import TransactionHistory

        rent_base = (
            period.indexed_amount
            if period.indexed_amount is not None
            else period.base_rent
        )
        period.total_amount = period_total(period, rent_base)
        total = round(period.total_amount or 0, 2)
        method = str(period.payment_method or "").strip().lower()
        status = self._status_value(period.payment_status)
        if self._is_exchange_method(method) and not self._period_has_real_cash_ledger(period):
            self._keep_exchange_covered(period, total)
            return
        historical = self._is_historical_method(method) or (
            status == PaymentStatusEnum.PAGADO.value
            and not self._is_exchange_method(method)
            and not self._period_has_real_cash_ledger(period)
        )

        if historical:
            period.amount_paid = total
            period.payment_status = PaymentStatusEnum.PAGADO
            txs = (
                self.db.query(Transaction)
                .filter(Transaction.period_id == period.id)
                .all()
            )
            positives = [
                tx
                for tx in txs
                if (tx.amount or 0) > 0
                and str(tx.method or "").strip().lower() != "nota_credito"
            ]
            if positives:
                positives[0].amount = total
                positives[0].remaining_amount = 0
                positives[0].method = "carga_inicial"
            hists = (
                self.db.query(TransactionHistory)
                .filter(TransactionHistory.period_id == period.id)
                .all()
            )
            hist_pos = [
                hist
                for hist in hists
                if (hist.amount or 0) > 0
                and str(hist.method or "").strip().lower() != "nota_credito"
            ]
            if hist_pos:
                hist_pos[0].amount = total
                hist_pos[0].method = "carga_inicial"
                hist_pos[0].period_total_amount = total
                hist_pos[0].period_amount_paid = total
                hist_pos[0].period_payment_status = PaymentStatusEnum.PAGADO.value
            return

        if status == PaymentStatusEnum.CONTRATO_TERMINADO.value:
            return

        paid = round(period.amount_paid or 0, 2)
        principal = round(period_rent(period, rent_base) + period_tax_total(period), 2)
        if paid + 0.009 >= principal and paid + 0.009 < total:
            period.late_fee_amount = 0
            period.total_amount = period_total(period, rent_base)
            total = round(period.total_amount or 0, 2)

        if paid <= 0.009:
            period.payment_status = PaymentStatusEnum.PENDIENTE
        elif paid + 0.009 >= total:
            period.payment_status = PaymentStatusEnum.PAGADO
        else:
            period.payment_status = PaymentStatusEnum.PARCIAL

        status = self._status_value(period.payment_status)
        remaining = max(0.0, round(total - paid, 2))
        (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.period_id == period.id)
            .update(
                {
                    TransactionHistory.period_amount_paid: paid,
                    TransactionHistory.period_total_amount: total,
                    TransactionHistory.period_payment_status: status,
                },
                synchronize_session=False,
            )
        )
        txs = (
            self.db.query(Transaction)
            .filter(Transaction.period_id == period.id)
            .all()
        )
        for tx in txs:
            if (tx.amount or 0) > 0 and str(tx.method or "").strip().lower() != "nota_credito":
                tx.remaining_amount = remaining

    def _apply_historical_rents(
        self,
        contract: RentalContract,
        tiers,
        *,
        sync_payments: bool = True,
    ) -> None:
        cur = getattr(contract.currency, "value", contract.currency) if contract.currency else ""
        if str(cur or "").upper() in ("DOLARES", "USD", "DOLAR"):
            return
        normalized = self._normalize_historical_rents(tiers)
        if not normalized:
            return
        periods = (
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.contract_id == contract.id)
            .order_by(ContractPeriod.start_date.asc())
            .all()
        )
        for period in periods:
            rent = self._rent_from_tiers(normalized, period.start_date)
            if rent is None:
                continue
            period.indexed_amount = rent
            period.total_amount = period_total(period, rent)
            if sync_payments:
                self._sync_period_payment_after_rent_change(period)

    def _catch_up_ipc_adjustments(
        self,
        contract: RentalContract,
        current_index_value: Optional[float] = None,
    ) -> None:
        """Bring a late-loaded contract's rent up to date.

        If the user typed IPC actual, apply the two-point formula
        alquiler = base * (ipc_actual / ipc_base) from the first checkpoint onward.
        Otherwise replay official IPC at each past checkpoint.
        """
        if contract.currency == CurrencyEnum.DOLARES:
            return
        index_val = getattr(contract.index_type, "value", contract.index_type) if contract.index_type else None
        if index_val != IndexTypeEnum.IPC.value:
            return
        if not contract.frequency_adjustment:
            return
        base_index = contract.base_index_value or contract.last_index_value
        if not base_index:
            return

        today = date.today()
        if contract.start_date >= today:
            return

        periods = sorted(
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.contract_id == contract.id)
            .all(),
            key=lambda p: p.start_date,
        )
        checkpoints = [
            p
            for p in periods
            if p.start_date <= today
            and self._should_apply_index(
                p.start_date, contract.start_date, contract.frequency_adjustment
            )
        ]
        if not checkpoints:
            return

        if current_index_value:
            self._apply_two_point_ipc(
                contract,
                periods,
                checkpoints,
                float(current_index_value),
                float(base_index),
            )
            return

        try:
            series = get_ipc_series(contract.start_date, today)
        except IpcServiceError as e:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    "No se pudo obtener el IPC histórico para actualizar el alquiler. "
                    f"{e}"
                ),
            ) from e

        last_index = float(base_index)
        current_rent = float(contract.base_rent or 0)

        for checkpoint in checkpoints:
            ipc_row = ipc_on_or_before(series, checkpoint.start_date)
            if not ipc_row:
                continue
            new_index = float(ipc_row["value"])
            if new_index <= 0 or last_index <= 0:
                continue
            if abs(new_index - last_index) < 0.0001:
                continue
            try:
                percent = variation_percent(new_index, last_index)
            except ValueError:
                continue
            current_rent = round(current_rent * (1 + percent / 100), 2)
            for period in periods:
                if period.start_date < checkpoint.start_date:
                    continue
                period.indexed_amount = current_rent
                period.total_amount = period_total(period, current_rent)
                if period.start_date == checkpoint.start_date:
                    period.applied_index_value = percent
                    period.index_type = contract.index_type
            last_index = new_index

        contract.last_index_value = last_index
        self.db.commit()

    def _apply_two_point_ipc(
        self,
        contract: RentalContract,
        periods: List[ContractPeriod],
        checkpoints: List[ContractPeriod],
        current_index: float,
        base_index: float,
    ) -> None:
        """alquiler_hoy = base_rent * (ipc_actual / ipc_base)."""
        if current_index <= 0 or base_index <= 0:
            return
        if abs(current_index - base_index) < 0.0001:
            contract.last_index_value = current_index
            self.db.commit()
            return
        try:
            percent = variation_percent(current_index, base_index)
        except ValueError:
            return
        new_rent = round(float(contract.base_rent or 0) * (1 + percent / 100), 2)
        first = checkpoints[0]
        last_cp = checkpoints[-1]
        for period in periods:
            if period.start_date < first.start_date:
                continue
            period.indexed_amount = new_rent
            period.total_amount = period_total(period, new_rent)
            if period.start_date == last_cp.start_date:
                period.applied_index_value = percent
                period.index_type = contract.index_type
        contract.last_index_value = current_index
        self.db.commit()

    def _reclassify_period_as_historical(self, period: ContractPeriod) -> None:
        """Treat existing ledger rows as initial load, not a real cash movement."""
        from models.transactions import Transaction
        from models.transaction_history import TransactionHistory

        hist_date = period.due_date or period.end_date or date.today()
        note = "Ya estaba cobrado (carga inicial). No es una transferencia de ahora."
        for tx in (
            self.db.query(Transaction)
            .filter(Transaction.period_id == period.id)
            .all()
        ):
            method = (tx.method or "").strip().lower()
            if method == "nota_credito" or (tx.amount or 0) < 0:
                continue
            tx.method = "carga_inicial"
            tx.date = hist_date
            tx.notes = note if not tx.notes else f"{tx.notes} | {note}"
        for hist in (
            self.db.query(TransactionHistory)
            .filter(TransactionHistory.period_id == period.id)
            .all()
        ):
            method = (hist.method or "").strip().lower()
            if method == "nota_credito" or (hist.amount or 0) < 0:
                continue
            hist.method = "carga_inicial"
            hist.date = hist_date
            hist.received_by = "DUENO"
            hist.remitted_to_owner = 1
            hist.remitted_at = hist.remitted_at or hist_date
            hist.notes = note if not hist.notes else f"{hist.notes} | {note}"

    def mark_period_already_collected(self, period: ContractPeriod) -> None:
        """Mark a period paid without counting it as a new transfer."""
        today = date.today()
        period.payment_status = PaymentStatusEnum.PAGADO
        period.amount_paid = period.total_amount or 0
        period.payment_method = "carga_inicial"
        period.payment_reference = "Ya estaba cobrado (carga inicial)"
        period.payment_date = period.due_date or period.end_date or today
        self._reclassify_period_as_historical(period)

    def _mark_past_periods_paid(self, contract: RentalContract) -> None:
        """Mark periods that already ended before today as paid (full amount)."""
        today = date.today()
        periods = (
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.contract_id == contract.id)
            .all()
        )
        for period in periods:
            if period.end_date and period.end_date < today:
                self.mark_period_already_collected(period)
        self.db.commit()

    def _should_apply_index(self, period_start: date, contract_start: date, freq_enum: AdjustmentFrequencyEnum):
        months_elapsed = (period_start.year - contract_start.year) * 12 + (period_start.month - contract_start.month)
        if months_elapsed <= 0:
            return False

        freq = freq_enum.value if isinstance(freq_enum, AdjustmentFrequencyEnum) else freq_enum
        steps = {
            AdjustmentFrequencyEnum.TRIMESTRAL.value: 3,
            AdjustmentFrequencyEnum.CUATRIMESTRAL.value: 4,
            AdjustmentFrequencyEnum.SEMESTRAL.value: 6,
        }
        step = steps.get(str(freq))
        if not step:
            return False
        return months_elapsed % step == 0

    def apply_index(
        self,
        contract_id: int,
        value: Optional[float] = None,
        new_index_value: Optional[float] = None,
    ) -> ContractResponse:
        """Apply a percentage index update to a single contract, forward-only."""
        contract = self.get_contract(contract_id)

        if contract.currency == CurrencyEnum.DOLARES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Los contratos en dólares no usan indexación"
            )
        if not contract.index_type or not contract.frequency_adjustment:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El contrato no tiene tipo de índice o frecuencia de ajuste"
            )

        reference = contract.last_index_value or contract.base_index_value
        resolved_new_index = new_index_value

        if value is None and resolved_new_index is not None and reference:
            try:
                value = variation_percent(float(resolved_new_index), float(reference))
            except ValueError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
        elif value is not None and resolved_new_index is None and reference:
            # Infer new index from % for storage
            resolved_new_index = round(float(reference) * (1 + float(value) / 100), 4)

        if value is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debés indicar el porcentaje de variación o el valor del índice nuevo"
            )

        def status_value(period):
            s = period.payment_status
            return s.value if hasattr(s, "value") else s

        def is_locked(period):
            return status_value(period) in (
                PaymentStatusEnum.PAGADO.value,
                PaymentStatusEnum.CONTRATO_TERMINADO.value,
            )

        periods = sorted(contract.periods, key=lambda p: p.start_date)
        if not periods:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El contrato no tiene períodos"
            )

        adjustment_period = None
        for period in periods:
            if is_locked(period):
                continue
            if not self._should_apply_index(
                period.start_date,
                contract.start_date,
                contract.frequency_adjustment
            ):
                continue
            if period.applied_index_value is not None:
                continue
            adjustment_period = period
            break

        # Legacy contracts may have speculative applied_index_value on several
        # future checkpoints from old create logic. Allow one forward apply.
        if not adjustment_period:
            candidates = [
                p for p in periods
                if not is_locked(p)
                and self._should_apply_index(
                    p.start_date,
                    contract.start_date,
                    contract.frequency_adjustment,
                )
            ]
            with_values = [p for p in candidates if p.applied_index_value is not None]
            if len(with_values) > 1:
                adjustment_period = candidates[0]

        if not adjustment_period:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No hay un período de ajuste pendiente para este contrato"
            )

        adjustment_date = adjustment_period.start_date

        prior_periods = [p for p in periods if p.start_date < adjustment_date]
        if prior_periods:
            base_amount = prior_periods[-1].indexed_amount or contract.base_rent
        else:
            base_amount = contract.base_rent

        new_amount = round(base_amount * (1 + value / 100), 2)

        for period in periods:
            if period.start_date < adjustment_date:
                continue
            if is_locked(period):
                continue

            period.indexed_amount = new_amount
            period.total_amount = period_total(period, new_amount)

            if period.id == adjustment_period.id:
                period.applied_index_value = value
                period.index_type = contract.index_type
            elif period.applied_index_value is not None and self._should_apply_index(
                period.start_date,
                contract.start_date,
                contract.frequency_adjustment,
            ):
                # Clear speculative future applications so the next real apply works
                period.applied_index_value = None
                period.index_id = None

        if resolved_new_index is not None:
            contract.last_index_value = float(resolved_new_index)
        elif contract.base_index_value is None and resolved_new_index is None:
            pass

        self.db.commit()
        self.db.refresh(contract)
        return ContractResponse.from_orm(contract)

    def get_contract(self, contract_id: int) -> RentalContract:
        contract = self.db.query(RentalContract).filter_by(id=contract_id).first()
        if not contract:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Contrato no encontrado"
            )
        return contract

    def _history_for_contract(self, contract: RentalContract) -> Optional[ContractHistory]:
        history = (
            self.db.query(ContractHistory)
            .filter(ContractHistory.rental_contract_id == contract.id)
            .first()
        )
        if history:
            return history
        return (
            self.db.query(ContractHistory)
            .filter(
                ContractHistory.property_id == contract.property_id,
                ContractHistory.tenant_id == contract.tenant_id,
                ContractHistory.start_date == contract.start_date,
            )
            .first()
        )

    def update_contract(self, contract_id: int, data: UpdateContractDTO) -> ContractResponse:
        contract = self.get_contract(contract_id)
        payload = data.dict(exclude_unset=True)
        mark_past = bool(payload.pop("mark_past_as_paid", False))
        historical_rents = payload.pop("historical_rents", None)
        if "real_agency_id" in payload:
            agency_id = payload["real_agency_id"]
            if agency_id:
                agency = (
                    self.db.query(RealAgency)
                    .filter(RealAgency.id == agency_id)
                    .first()
                )
                if not agency:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Agencia inmobiliaria no encontrada",
                    )
        old_tgi_mode = str(getattr(contract, "tgi_mode", None) or "").strip().lower()
        tgi_account = payload.pop("tgi_account", None)
        tgi_code = payload.pop("tgi_code", None)
        # El TGI de cada mes vive en el período. El del contrato es solo un valor
        # inicial y no se copia a los meses ya creados.
        payload.pop("tgi_amount", None)
        payload.pop("epe_amount", None)
        payload.pop("api_amount", None)
        payload.pop("fire_insurance_amount", None)
        for field, value in payload.items():
            if field == "tgi_mode":
                value = str(value or "").strip().lower() or None
            setattr(contract, field, value)
        self._store_tgi_credentials(contract, tgi_account, tgi_code)
        self._validate_tgi(contract)
        self.db.flush()
        self._apply_service_amounts(contract, unpaid_only=True)
        if historical_rents:
            self._apply_historical_rents(contract, historical_rents, sync_payments=True)
        if mark_past:
            self._mark_past_periods_paid(contract)
        else:
            self.db.commit()
        self.db.refresh(contract)
        response = ContractResponse.from_orm(contract)
        switched_to_siat = self._tgi_is_variable(contract) and old_tgi_mode != "siat"
        if switched_to_siat:
            return self._attach_tgi_sync(response, self._try_sync_tgi(contract))
        return response

    def update_period_rent(
        self,
        period_id: int,
        indexed_amount: float,
        apply_forward: bool = False,
    ) -> ContractPeriodResponse:
        period = (
            self.db.query(ContractPeriod)
            .filter(ContractPeriod.id == period_id)
            .first()
        )
        if not period:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Período no encontrado",
            )
        contract = period.contract
        if not contract:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Contrato no encontrado",
            )
        cur = getattr(contract.currency, "value", contract.currency) if contract.currency else ""
        if str(cur or "").upper() in ("DOLARES", "USD", "DOLAR"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Los contratos en dólares no usan tramos de indexación",
            )
        amount = round(float(indexed_amount), 2)
        if amount <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El alquiler debe ser mayor a 0",
            )
        if self._status_value(period.payment_status) == PaymentStatusEnum.CONTRATO_TERMINADO.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se puede cambiar el alquiler de un período finalizado",
            )

        targets = [period]
        if apply_forward:
            following = (
                self.db.query(ContractPeriod)
                .filter(
                    ContractPeriod.contract_id == contract.id,
                    ContractPeriod.start_date > period.start_date,
                )
                .order_by(ContractPeriod.start_date.asc())
                .all()
            )
            targets.extend(
                p
                for p in following
                if self._status_value(p.payment_status)
                != PaymentStatusEnum.CONTRATO_TERMINADO.value
            )

        for target in targets:
            target.indexed_amount = amount
            self._sync_period_payment_after_rent_change(target)

        self.db.commit()
        self.db.refresh(period)
        return ContractPeriodResponse.from_orm(period)

    def attach_document(self, contract_id: int, document_path: str) -> ContractResponse:
        contract = self.get_contract(contract_id)
        contract.document_path = document_path
        history = self._history_for_contract(contract)
        if history:
            history.document_path = document_path
        self.db.commit()
        self.db.refresh(contract)
        return ContractResponse.from_orm(contract)
    
    def get_all_contracts(self) -> List[ContractResponse]:
        contracts = self.db.query(RentalContract).all()
        return [ContractResponse.from_orm(c) for c in contracts]
    

    
    def get_pending_contracts(self) -> List[ContractResponse]:
        """Obtiene todos los contratos con periodos pendientes de pago"""
        today = date.today()
        contracts = self.db.query(RentalContract)\
            .join(ContractPeriod)\
            .filter(
                ContractPeriod.payment_status != 'PAGADO',
                RentalContract.start_date <= today,
                RentalContract.end_date >= today
            )\
            .distinct()\
            .all()

        return [ContractResponse.from_orm(c) for c in contracts]


    def get_overdue_periods(self, contract_id: int) -> List[ContractPeriodResponse]:
        today = date.today()
        periods = self.db.query(ContractPeriod)\
            .filter(
                ContractPeriod.contract_id == contract_id,
                ContractPeriod.due_date < today,
                ContractPeriod.payment_status != 'PAGADO'
            ).all()

        return [ContractPeriodResponse.from_orm(p) for p in periods]
    

    def _close_unpaid_after_end(
        self,
        contract: RentalContract,
        end_date: Optional[date] = None,
        *,
        waive_current_month: bool = False,
        note: Optional[str] = None,
    ) -> int:
        """Mark unpaid periods after the leave date as CONTRATO_TERMINADO."""
        end_date = end_date or contract.end_date
        if not end_date:
            return 0
        unpaid = (
            self.db.query(ContractPeriod)
            .filter(
                ContractPeriod.contract_id == contract.id,
                ContractPeriod.payment_status != PaymentStatusEnum.PAGADO,
                ContractPeriod.payment_status != PaymentStatusEnum.CONTRATO_TERMINADO,
            )
            .all()
        )
        ref = f"BAJA-{contract.id}"
        text = note or (
            f"Período posterior a la baja ({end_date.isoformat()}). No corresponde cobro."
        )
        closed = 0
        for period in unpaid:
            after_leave = period.start_date and period.start_date > end_date
            leave_month = (
                waive_current_month
                and period.start_date
                and period.end_date
                and period.start_date <= end_date <= period.end_date
            )
            if not (after_leave or leave_month):
                continue
            period.payment_status = PaymentStatusEnum.CONTRATO_TERMINADO
            period.payment_reference = ref
            period.termination_note = (
                f"{text.rstrip('.')}. Mes de la baja sin cobrar."
                if leave_month and not after_leave
                else text
            )
            period.total_amount = period.amount_paid or 0
            closed += 1
        return closed

    def release_properties_from_ended_contracts(self):
        """Free units whose end_date already passed. Scheduled terminations always free after that date."""
        today = date.today()

        cancelled = (
            self.db.query(RentalContract)
            .filter(RentalContract.status == 0)
            .all()
        )
        for contract in cancelled:
            term = getattr(contract, "termination", None)
            self._close_unpaid_after_end(
                contract,
                contract.end_date,
                waive_current_month=bool(term and term.waive_current_month),
            )

        contracts = (
            self.db.query(RentalContract)
            .filter(
                RentalContract.end_date < today,
                RentalContract.status == 1,
            )
            .all()
        )

        for contract in contracts:
            has_termination = contract.termination is not None
            has_pending_debt = any(
                p.payment_status
                in [
                    PaymentStatusEnum.PENDIENTE,
                    PaymentStatusEnum.VENCIDO,
                    PaymentStatusEnum.POR_VENCER,
                    PaymentStatusEnum.PARCIAL,
                ]
                for p in contract.periods
            )

            # After a scheduled leave date, free the unit even if there is unpaid debt
            if has_termination or not has_pending_debt:
                term = getattr(contract, "termination", None)
                self._close_unpaid_after_end(
                    contract,
                    contract.end_date,
                    waive_current_month=bool(term and term.waive_current_month),
                )
                contract.status = 0

        self.db.commit()

    def cancel_contract(
        self,
        contract_id: int,
        *,
        cancelled_by: str,
        reason: str,
        effective_date: date,
        settlement_amount: float = 0.0,
        settlement_direction: str = "SIN_MONTO",
        waive_remaining_rent: bool = False,
        waive_current_month: bool = False,
        receipt_path: str | None = None,
        receipt_original_name: str | None = None,
        commit: bool = True,
    ):
        from models.contract_termination import (
            ContractTermination,
            CancellationPartyEnum,
            SettlementDirectionEnum,
        )

        contract = self.get_contract(contract_id)

        if contract.status == 0:
            raise HTTPException(status_code=400, detail="El contrato ya está cancelado")

        existing_term = (
            self.db.query(ContractTermination)
            .filter(ContractTermination.rental_contract_id == contract.id)
            .first()
        )
        if existing_term:
            raise HTTPException(
                status_code=400,
                detail="Este contrato ya tiene una baja registrada",
            )

        if effective_date < contract.start_date:
            raise HTTPException(
                status_code=400,
                detail="La fecha de baja no puede ser anterior al inicio del contrato",
            )

        try:
            party = CancellationPartyEnum(cancelled_by)
            direction = SettlementDirectionEnum(settlement_direction)
            if direction != SettlementDirectionEnum.SIN_MONTO and settlement_amount <= 0:
                raise HTTPException(
                    status_code=400,
                    detail="Indicá el monto del acuerdo de terminación",
                )
            if direction == SettlementDirectionEnum.SIN_MONTO:
                settlement_amount = 0.0

            today = date.today()
            next_month_start = today.replace(day=1) + relativedelta(months=1)

            ref = f"BAJA-{contract_id}"
            note = (
                f"Baja contrato {ref}. Solicitado por {party.value}. "
                f"Ocupación hasta {effective_date.isoformat()}. Motivo: {reason}"
            )
            if waive_remaining_rent:
                note += (
                    f". Sin alquiler desde {next_month_start.isoformat()} "
                    f"hasta la fecha de salida."
                )

            unpaid = (
                self.db.query(ContractPeriod)
                .filter(
                    ContractPeriod.contract_id == contract_id,
                    ContractPeriod.payment_status != PaymentStatusEnum.PAGADO,
                )
                .all()
            )

            annulled = []
            for period in unpaid:
                after_leave = period.start_date > effective_date
                waived_stay = (
                    waive_remaining_rent
                    and period.start_date >= next_month_start
                    and period.start_date <= effective_date
                )
                leave_month = (
                    waive_current_month
                    and period.start_date <= effective_date <= period.end_date
                )
                if after_leave or waived_stay or leave_month:
                    period.payment_status = PaymentStatusEnum.CONTRATO_TERMINADO
                    period.payment_reference = ref
                    period.termination_note = (
                        f"{note.rstrip('.')}. Mes de la baja sin cobrar (cubierto por el acuerdo de baja)."
                        if leave_month and not after_leave
                        else note
                    )
                    period.total_amount = period.amount_paid or 0
                    annulled.append(period)

            # Stay occupied until effective_date; free only if leaving today/past
            contract.end_date = effective_date
            contract.status = 0 if effective_date <= today else 1
            contract.notes = (
                (contract.notes + " | " if contract.notes else "") + note
            )

            termination = ContractTermination(
                rental_contract_id=contract.id,
                cancelled_by=party,
                reason=reason,
                settlement_amount=settlement_amount,
                settlement_direction=direction,
                effective_date=effective_date,
                waive_remaining_rent=waive_remaining_rent,
                waive_current_month=waive_current_month,
                receipt_path=receipt_path,
                receipt_original_name=receipt_original_name,
            )
            self.db.add(termination)

            history = self._history_for_contract(contract)
            if history:
                history.end_date = effective_date
                history.cancelled = 1
                history.rental_contract_id = contract.id
                history.cancellation_reason = reason
                history.cancelled_by = party.value
                history.settlement_amount = settlement_amount
                history.settlement_direction = direction.value
                history.receipt_path = receipt_path

            if direction != SettlementDirectionEnum.SIN_MONTO and settlement_amount:
                from models.transaction_history import TransactionHistory
                from services.transaction_service import normalize_currency

                signed = (
                    settlement_amount
                    if direction == SettlementDirectionEnum.INQUILINO_A_PROPIETARIO
                    else -settlement_amount
                )
                owner = contract_owner(contract)
                tenant = contract.tenant
                self.db.add(
                    TransactionHistory(
                        transaction_id=None,
                        amount=signed,
                        date=effective_date,
                        method="baja",
                        notes=note,
                        contract_id=contract.id,
                        owner_id=owner.id if owner else None,
                        owner_name=owner.name if owner else "Sin dueño",
                        tenant_id=tenant.id if tenant else None,
                        tenant_name=tenant.name if tenant else "Sin inquilino",
                        property_direction=contract_location_label(contract),
                        period_id=None,
                        period_start_date=effective_date,
                        period_end_date=effective_date,
                        period_due_date=effective_date,
                        period_total_amount=abs(signed),
                        period_amount_paid=abs(signed),
                        period_payment_status="BAJA",
                        currency=normalize_currency(getattr(contract, "currency", None)),
                        received_by="DUENO",
                        remitted_to_owner=1,
                    )
                )

            self._close_unpaid_after_end(
                contract,
                effective_date,
                waive_current_month=waive_current_month,
                note=note,
            )

            if commit:
                self.db.commit()
            else:
                self.db.flush()
            return {
                "message": "Baja registrada correctamente",
                "contract_id": contract.id,
                "effective_date": effective_date.isoformat(),
                "still_occupied": contract.status == 1,
                "waive_remaining_rent": waive_remaining_rent,
                "waive_current_month": waive_current_month,
                "annulled_periods": len(annulled),
                "termination_id": termination.id,
                "receipt_path": receipt_path,
            }

        except HTTPException:
            if commit:
                self.db.rollback()
            raise
        except Exception as e:
            if commit:
                self.db.rollback()
            raise HTTPException(status_code=500, detail=f"Error al cancelar el contrato: {str(e)}")
