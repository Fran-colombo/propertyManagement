import os
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from database import SessionLocal, init_db, UPLOADS_ROOT

init_db()

from services.rental_contract_service import RentalContractService
from controllers import tenant_controller, user_controller, owner_controller, property_controller, rental_contract_controller, contract_period_controller, transaction_controller, garage_controller, real_agency_controller, index_controller, contract_history_controller, property_sale_controller, reports_controller, notification_controller, settings_controller, admin_controller, reconciliation_controller
from scheduler_tasks import init_scheduler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from apscheduler.schedulers.background import BackgroundScheduler

app = FastAPI()
bg_scheduler = BackgroundScheduler()


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    print(f"[unhandled] {request.method} {request.url.path}: {exc}", flush=True)
    return JSONResponse(status_code=500, content={"detail": "Error interno del servidor"})


@app.get("/health")
def health():
    return {"status": "ok"}

_default_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:8081",
    "http://127.0.0.1:8081",
    "http://69.197.176.243:10046",
    "http://69.197.176.243:10047",
    "http://69.197.176.243:10054",
]
_extra = os.getenv("CORS_ORIGINS", "")
allow_origins = [o.strip() for o in _extra.split(",") if o.strip()] or list(_default_origins)
for origin in _default_origins:
    if origin not in allow_origins:
        allow_origins.append(origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


app.include_router(user_controller.router)
app.include_router(tenant_controller.router)
app.include_router(owner_controller.router)
app.include_router(property_controller.router)
app.include_router(property_sale_controller.router)
app.include_router(rental_contract_controller.router)
app.include_router(contract_period_controller.router)
app.include_router(transaction_controller.router)
app.include_router(garage_controller.router)
app.include_router(real_agency_controller.router)
app.include_router(index_controller.router)
app.include_router(contract_history_controller.router)
app.include_router(reports_controller.router)
app.include_router(notification_controller.router)
app.include_router(settings_controller.router)
app.include_router(admin_controller.router)
app.include_router(reconciliation_controller.router)

_uploads_root = os.path.abspath(UPLOADS_ROOT)
os.makedirs(_uploads_root, exist_ok=True)
os.makedirs(os.path.join(_uploads_root, "terminations"), exist_ok=True)
os.makedirs(os.path.join(_uploads_root, "contracts"), exist_ok=True)
os.makedirs(os.path.join(_uploads_root, "signatures"), exist_ok=True)
app.mount("/uploads", StaticFiles(directory=_uploads_root), name="uploads")


def _release_ended_contracts_job():
    db = SessionLocal()
    try:
        RentalContractService(db).release_properties_from_ended_contracts()
    finally:
        db.close()


@app.on_event("startup")
def startup_event():
    try:
        init_scheduler()
    except Exception as e:
        print(f"[scheduler] ERROR: {e}", flush=True)
    db = SessionLocal()
    try:
        from services import user_service
        try:
            user_service.ensure_admin_from_env(db)
        except Exception as e:
            print(f"[seed] ERROR creating admin: {e}", flush=True)

        if not bg_scheduler.running:
            bg_scheduler.add_job(
                _release_ended_contracts_job,
                "interval",
                hours=24,
                id="release_ended_contracts",
                replace_existing=True,
            )
            bg_scheduler.start()
    except Exception as e:
        print(f"[startup] ERROR: {e}", flush=True)
    finally:
        db.close()


@app.on_event("shutdown")
def shutdown_event():
    if bg_scheduler.running:
        bg_scheduler.shutdown(wait=False)
