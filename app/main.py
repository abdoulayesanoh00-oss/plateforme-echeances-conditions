"""Point d'entrée de l'application FastAPI."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import BASE_DIR, settings
from .database import SessionLocal, init_db
from .routers import api, web
from .security import NotAuthenticated
from .seed import seed_demo, seed_reference

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def daily_job() -> None:
    from .services import alerts

    with SessionLocal() as db:
        report = alerts.run(db)
        logging.getLogger("pec.scheduler").info("Alertes : %s", report)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if settings.secret_key == "change-me-en-production":
        logging.getLogger("pec").warning("SECRET_KEY par défaut : à remplacer avant toute mise en production")
    with SessionLocal() as db:
        seed_reference(db)
        import os
        if os.getenv("SEED_DEMO", "1") == "1":
            seed_demo(db)
    scheduler = None
    if settings.enable_scheduler:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(daily_job, "cron", hour=settings.daily_job_hour, minute=0, id="alertes")
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan,
              description="Référentiel unique, alertes d'échéance, workflow de renouvellement et rapprochement Flexcube.")
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax", max_age=8 * 3600)
app.mount("/static", StaticFiles(directory=BASE_DIR / "app" / "static"), name="static")
app.include_router(web.router)
app.include_router(api.router)


@app.exception_handler(NotAuthenticated)
async def _login_redirect(request: Request, exc: NotAuthenticated):
    if request.url.path.startswith("/api/"):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "Authentification requise"}, status_code=401)
    return RedirectResponse(f"/login?next={request.url.path}", status_code=303)


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}
