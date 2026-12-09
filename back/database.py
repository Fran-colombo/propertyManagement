import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from models.base import Base


def _resolve_data_dir() -> str:
    """Docker copies back/ to /app and mounts the volume at /app/properties_data.
    Locally the SQLite file lives at repo_root/properties_data."""
    override = os.getenv("PROPERTIES_DATA_DIR", "").strip()
    if override:
        return os.path.abspath(override)
    here = os.path.dirname(os.path.abspath(__file__))
    next_to_app = os.path.join(here, "properties_data")
    repo_root = os.path.join(here, "..", "properties_data")
    if os.path.isdir(next_to_app):
        return os.path.abspath(next_to_app)
    return os.path.abspath(repo_root)


DATA_DIR = _resolve_data_dir()
DB_PATH = os.path.join(DATA_DIR, "properties.db")
UPLOADS_ROOT = os.path.join(DATA_DIR, "uploads")

db_folder = os.path.dirname(DB_PATH)
os.makedirs(db_folder, exist_ok=True)

SQLALCHEMY_DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    from models.property import Property, Garage, RealAgency
    from models.person import Tenant, Owner
    from models.contract import RentalContract
    from models.contract_period import ContractPeriod
    from models.index import Index
    from models.transactions import Transaction
    from models.transaction_history import TransactionHistory  # noqa: F401
    from models.property_sale import PropertySale, PropertySalePayment  # noqa: F401
    from models.contract_termination import ContractTermination  # noqa: F401
    from models.contract_history import ContractHistory  # noqa: F401
    from models.user_model import User  # noqa: F401
    from models.reminder_log import ReminderLog  # noqa: F401
    from models.app_setting import AppSetting  # noqa: F401
    from models.incoming_payment import IncomingPayment  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()
    _relax_property_sales_property_id()
    _patch_period_due_dates()
    _backfill_payment_codes()


def _ensure_sqlite_columns():
    """Add new columns on existing SQLite DBs without a full migration tool."""
    from sqlalchemy import text, inspect

    inspector = inspect(engine)
    alterations = {
        "all_contracts": {
            "rental_contract_id": "INTEGER",
            "cancellation_reason": "TEXT",
            "cancelled_by": "TEXT",
            "settlement_amount": "FLOAT",
            "settlement_direction": "TEXT",
            "receipt_path": "TEXT",
            "document_path": "TEXT",
            "tenant_name": "TEXT",
        },
        "rental_contracts": {
            "document_path": "TEXT",
            "base_index_value": "FLOAT",
            "last_index_value": "FLOAT",
            "epe_amount": "FLOAT",
            "tgi_amount": "FLOAT",
            "tgi_account": "TEXT",
            "tgi_code": "TEXT",
            "tgi_mode": "TEXT",
            "tgi_debt_plan": "TEXT",
            "api_amount": "FLOAT",
            "fire_insurance_amount": "FLOAT",
            "payment_code": "TEXT",
        },
        "tenants": {
            "cuit": "TEXT",
        },
        "contract_periods": {
            "termination_note": "TEXT",
            "is_prorated": "BOOLEAN DEFAULT 0",
            "proration_note": "TEXT",
            "late_fee_amount": "FLOAT DEFAULT 0",
            "discount_amount": "FLOAT DEFAULT 0",
            "discount_note": "TEXT",
            "tgi_detail": "TEXT",
        },
        "contract_terminations": {
            "waive_remaining_rent": "BOOLEAN DEFAULT 0",
            "waive_current_month": "BOOLEAN DEFAULT 0",
        },
        "transaction_history": {
            "currency": "TEXT",
            "received_by": "TEXT DEFAULT 'DUENO'",
            "remitted_to_owner": "INTEGER DEFAULT 1",
            "remitted_at": "DATE",
            "sale_id": "INTEGER",
        },
        "properties": {
            "management_status": "TEXT DEFAULT 'ACTIVE'",
            "tgi_account": "TEXT",
            "tgi_code": "TEXT",
        },
        "property_sale_payments": {
            "kind": "TEXT DEFAULT 'cuota'",
        },
        "property_sales": {
            "document_path": "TEXT",
            "garage_id": "INTEGER",
            "buyer_phone": "TEXT",
            "buyer_email": "TEXT",
        },
        "garages": {
            "management_status": "TEXT DEFAULT 'ACTIVE'",
        },
    }

    with engine.begin() as conn:
        for table, cols in alterations.items():
            if table not in inspector.get_table_names():
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for col, col_type in cols.items():
                if col not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))

        if (
            "properties" in inspector.get_table_names()
            and "rental_contracts" in inspector.get_table_names()
        ):
            conn.execute(
                text(
                    """
                    UPDATE properties
                    SET tgi_account = (
                        SELECT rc.tgi_account FROM rental_contracts rc
                        WHERE rc.property_id = properties.id
                          AND rc.tgi_account IS NOT NULL
                          AND TRIM(rc.tgi_account) != ''
                        ORDER BY rc.id DESC LIMIT 1
                    )
                    WHERE tgi_account IS NULL OR TRIM(tgi_account) = ''
                    """
                )
            )
            conn.execute(
                text(
                    """
                    UPDATE properties
                    SET tgi_code = (
                        SELECT rc.tgi_code FROM rental_contracts rc
                        WHERE rc.property_id = properties.id
                          AND rc.tgi_code IS NOT NULL
                          AND TRIM(rc.tgi_code) != ''
                        ORDER BY rc.id DESC LIMIT 1
                    )
                    WHERE tgi_code IS NULL OR TRIM(tgi_code) = ''
                    """
                )
            )
            conn.execute(
                text(
                    """
                    UPDATE rental_contracts
                    SET tgi_mode = 'siat'
                    WHERE pays_tgi = 1
                      AND (tgi_mode IS NULL OR TRIM(tgi_mode) = '')
                      AND tgi_account IS NOT NULL
                      AND TRIM(tgi_account) != ''
                    """
                )
            )
            conn.execute(
                text(
                    """
                    UPDATE rental_contracts
                    SET tgi_mode = 'manual'
                    WHERE pays_tgi = 1
                      AND (tgi_mode IS NULL OR TRIM(tgi_mode) = '')
                    """
                )
            )

        if "all_contracts" in inspector.get_table_names():
            conn.execute(
                text(
                    """
                    UPDATE all_contracts
                    SET tenant_name = (
                        SELECT tenants.name FROM tenants WHERE tenants.id = all_contracts.tenant_id
                    )
                    WHERE tenant_name IS NULL OR TRIM(tenant_name) = ''
                    """
                )
            )

        # SQLAlchemy used to treat Property.rental_contract as one-to-one and
        # null property_id on the previous contract when a new one was created.
        if (
            "all_contracts" in inspector.get_table_names()
            and "rental_contracts" in inspector.get_table_names()
        ):
            conn.execute(
                text(
                    """
                    UPDATE rental_contracts
                    SET property_id = (
                        SELECT ac.property_id
                        FROM all_contracts ac
                        WHERE ac.rental_contract_id = rental_contracts.id
                          AND ac.property_id IS NOT NULL
                          AND (
                            ac.property_address IS NULL
                            OR ac.property_address NOT LIKE 'Garage N°%'
                          )
                        ORDER BY ac.id DESC
                        LIMIT 1
                    )
                    WHERE property_id IS NULL
                      AND EXISTS (
                        SELECT 1
                        FROM all_contracts ac
                        WHERE ac.rental_contract_id = rental_contracts.id
                          AND ac.property_id IS NOT NULL
                          AND (
                            ac.property_address IS NULL
                            OR ac.property_address NOT LIKE 'Garage N°%'
                          )
                      )
                    """
                )
            )

        if "property_sale_payments" in inspector.get_table_names():
            conn.execute(
                text(
                    """
                    UPDATE property_sale_payments
                    SET kind = 'cuota'
                    WHERE kind IS NULL OR TRIM(kind) = ''
                    """
                )
            )

        if "properties" in inspector.get_table_names():
            conn.execute(
                text(
                    """
                    UPDATE properties
                    SET management_status = 'ACTIVE'
                    WHERE management_status IS NULL OR TRIM(management_status) = ''
                    """
                )
            )

        if "transaction_history" in inspector.get_table_names():
            conn.execute(
                text(
                    """
                    UPDATE transaction_history
                    SET currency = COALESCE((
                        SELECT rental_contracts.currency
                        FROM contract_periods
                        JOIN rental_contracts
                          ON rental_contracts.id = contract_periods.contract_id
                        WHERE contract_periods.id = transaction_history.period_id
                    ), 'PESOS')
                    WHERE currency IS NULL OR TRIM(currency) = ''
                    """
                )
            )
            conn.execute(
                text(
                    """
                    UPDATE transaction_history
                    SET received_by = 'DUENO'
                    WHERE received_by IS NULL OR TRIM(received_by) = ''
                    """
                )
            )
            conn.execute(
                text(
                    """
                    UPDATE transaction_history
                    SET remitted_to_owner = 1
                    WHERE remitted_to_owner IS NULL
                    """
                )
            )


def _relax_property_sales_property_id():
    """Garage sales need property_sales.property_id nullable; SQLite can only
    drop NOT NULL by rebuilding the table. Backs up the DB file first."""
    import shutil
    from sqlalchemy import text, inspect
    from sqlalchemy.schema import CreateTable
    from models.property_sale import PropertySale

    inspector = inspect(engine)
    if "property_sales" not in inspector.get_table_names():
        return
    with engine.connect() as conn:
        info = conn.execute(text("PRAGMA table_info(property_sales)")).mappings().all()
    property_col = next((col for col in info if col["name"] == "property_id"), None)
    if not property_col or not property_col["notnull"]:
        return

    backup = f"{DB_PATH}.bak-antes-ventas-cocheras"
    if os.path.exists(DB_PATH) and not os.path.exists(backup):
        shutil.copy2(DB_PATH, backup)

    old_cols = [col["name"] for col in info]
    new_cols = [col.name for col in PropertySale.__table__.columns]
    shared = ", ".join(col for col in new_cols if col in old_cols)
    create_sql = str(CreateTable(PropertySale.__table__).compile(engine)).replace(
        "CREATE TABLE property_sales ", "CREATE TABLE property_sales_new ", 1
    )
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS property_sales_new"))
        conn.execute(text(create_sql))
        conn.execute(
            text(f"INSERT INTO property_sales_new ({shared}) SELECT {shared} FROM property_sales")
        )
        conn.execute(text("DROP TABLE property_sales"))
        conn.execute(text("ALTER TABLE property_sales_new RENAME TO property_sales"))
    print(f"[db] property_sales rebuilt (backup: {backup})", flush=True)


def _backfill_payment_codes():
    from models.contract import RentalContract

    db = SessionLocal()
    try:
        rows = (
            db.query(RentalContract)
            .filter(
                (RentalContract.payment_code == None) | (RentalContract.payment_code == "")  # noqa: E711
            )
            .all()
        )
        for row in rows:
            row.payment_code = f"ALQ-{row.id}"
        if rows:
            db.commit()
    except Exception as e:
        db.rollback()
        print(f"[db] payment-code backfill skipped: {e}", flush=True)
    finally:
        db.close()


def _patch_period_due_dates():
    """Move due dates to the 10th of each month and refresh overdue status."""
    from datetime import date, timedelta
    from models.contract_period import ContractPeriod
    from schemas.enums.enums import PaymentStatusEnum
    from utils.proration import period_due_date

    db = SessionLocal()
    try:
        today = date.today()
        week = today + timedelta(days=7)
        open_statuses = {
            PaymentStatusEnum.PENDIENTE.value,
            PaymentStatusEnum.POR_VENCER.value,
            PaymentStatusEnum.VENCIDO.value,
        }
        for period in db.query(ContractPeriod).all():
            if period.start_date and period.end_date:
                period.due_date = period_due_date(period.start_date, period.end_date)
            status = (
                period.payment_status.value
                if hasattr(period.payment_status, "value")
                else period.payment_status
            )
            if status not in open_statuses or not period.due_date:
                continue
            if period.due_date < today:
                period.payment_status = PaymentStatusEnum.VENCIDO
            elif period.due_date <= week:
                period.payment_status = PaymentStatusEnum.POR_VENCER
            else:
                period.payment_status = PaymentStatusEnum.PENDIENTE
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[db] due-date patch skipped: {e}", flush=True)
    finally:
        db.close()

