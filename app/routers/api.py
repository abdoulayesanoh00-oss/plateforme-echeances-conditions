"""API REST (JSON) – documentation interactive sur /docs.

Authentification : session web ou en-tête « X-API-Key » (variable API_KEY) pour les intégrations
(ordonnanceur, extraction Flexcube automatisée).
"""
from __future__ import annotations

import os
from datetime import date

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Memo, MemoStatus, Role, User
from ..security import NotAuthenticated, current_user
from ..services import alerts, kpis, reconciliation

router = APIRouter(prefix="/api", tags=["API"])


def api_user(request: Request, x_api_key: str | None = Header(None), db: Session = Depends(get_db)) -> User:
    key = os.getenv("API_KEY")
    if key and x_api_key == key:
        user = db.scalar(select(User).where(User.role == Role.ADMIN, User.active.is_(True)))
        if user:
            return user
    try:
        return current_user(request, db)
    except NotAuthenticated:
        raise HTTPException(status_code=401, detail="Authentification requise")


class ConditionOut(BaseModel):
    product_code: str
    label: str
    approved_value: float
    general_value: float
    unit: str
    account_no: str | None


class MemoOut(BaseModel):
    id: int
    cust_no: str
    client: str
    segment: str
    reference: str
    status: str
    effective_date: date
    expiry_date: date
    days_left: int
    domiciliation_pct: float | None
    has_pdf: bool
    conditions: list[ConditionOut]


def _memo_out(m: Memo, today: date) -> MemoOut:
    return MemoOut(id=m.id, cust_no=m.client.cust_no, client=m.client.name, segment=m.client.segment.value,
                   reference=m.reference, status=m.status.value, effective_date=m.effective_date,
                   expiry_date=m.expiry_date, days_left=m.days_left(today), domiciliation_pct=m.domiciliation_pct,
                   has_pdf=bool(m.pdf_path),
                   conditions=[ConditionOut(product_code=c.product_code, label=c.product.label,
                                            approved_value=c.approved_value, general_value=c.product.general_value,
                                            unit=c.product.unit, account_no=c.account_no) for c in m.conditions])


@router.get("/memos", response_model=list[MemoOut])
def list_memos(status: MemoStatus | None = None, horizon_days: int | None = None,
               user: User = Depends(api_user), db: Session = Depends(get_db)):
    today = date.today()
    stmt = select(Memo).order_by(Memo.expiry_date)
    if status:
        stmt = stmt.where(Memo.status == status)
    memos = db.scalars(stmt).all()
    if horizon_days is not None:
        memos = [m for m in memos if m.days_left(today) <= horizon_days]
    return [_memo_out(m, today) for m in memos]


@router.get("/dashboard")
def dashboard(user: User = Depends(api_user), db: Session = Depends(get_db)):
    k = kpis.dashboard(db)
    return {"date": k["today"], "conditions_actives": k["active"], "echeances_90j": k["upcoming_count"],
            "memos_echus": len(k["expired"]), "manque_a_gagner_echus": k["expired_shortfall"],
            "renouvellements_en_cours": k["open_renewals"], "alertes_ouvertes": k["open_alerts"],
            "exceptions_dernier_rapprochement": k["exceptions"], "repartition_echeances": k["buckets"]}


@router.post("/alertes/executer")
def run_alerts(user: User = Depends(api_user), db: Session = Depends(get_db)):
    r = alerts.run(db, actor=user.username)
    return {"memos_controles": r.checked, "alertes_emises": r.alerts_created, "memos_echus": r.expired}


@router.get("/retour-cg")
def retour_cg(user: User = Depends(api_user), db: Session = Depends(get_db)):
    return alerts.return_to_general(db)


@router.post("/rapprochement")
async def reconcile(fichier: UploadFile = File(...), reference_date: date | None = None,
                    user: User = Depends(api_user), db: Session = Depends(get_db)):
    rows = reconciliation.parse_file(fichier.filename or "extraction.csv", await fichier.read())
    imp = reconciliation.reconcile(db, rows, reference_date or date.today(), fichier.filename or "api", user.username)
    return {"import_id": imp.id, "lignes": len(imp.lines), "synthese": reconciliation.summary(imp)}
